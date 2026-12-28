<!--- What every server test file can call. Listed in docs/testing.md. --->
<cfscript>
    variables.moopaTest = { "checks": 0, "calling": false };
    variables.lib = application.lib;

    // Passes when ok is true. found is what to print when it isn't.
    function check(required string label, required boolean ok, any found = "") {
        moopaTest.checks++;
        if (!arguments.ok) _failed(arguments.label, "true", arguments.found);
    }

    // Structs, arrays and text are compared exactly, letter case included. Numbers by value.
    function expectEqual(required string label, required any found, required any expected) {
        moopaTest.checks++;
        if (!_same(arguments.found, arguments.expected)) _failed(arguments.label, arguments.expected, arguments.found);
    }

    // The call must be refused with a message that has these words in it.
    function expectRefusal(required string label, required string words, required function call) {
        if (!len(trim(arguments.words))) throw(message = "expectRefusal needs words from the message, or any error would pass: " & arguments.label);
        var said = refusal(arguments.call);
        moopaTest.checks++;
        if (!findNoCase(arguments.words, said)) _failed(arguments.label, "refused, saying: " & arguments.words, len(said) ? said : "it was not refused");
    }

    // Why a call was refused, or an empty string when it wasn't.
    function refusal(required function call) {
        try {
            arguments.call();
        } catch (any e) {
            // A page would see a server error and not the message, so this isn't a refusal.
            if (e.type == "moopa_test.endpoint_failed") rethrow;
            return len(e.message) ? e.message : "an error with no message";
        }
        return "";
    }

    // Calls an endpoint as a page does, and answers what the page would get. address is the page's, with any ?id= on it.
    // as is the id of who is signed in, or an empty string for nobody. A refusal is thrown, for expectRefusal.
    // Who may use the endpoint isn't checked here: that is mayUse.
    function callEndpoint(required string address, required string endpoint, required string as, struct data = {}, boolean sysadmin = false) {
        var call = arguments;
        return _asRequest(arguments.address, arguments.endpoint, arguments.as, arguments.data, arguments.sysadmin, function(found) {
            var content = "";
            cfheader(statuscode = 200);
            try {
                content = _dispatch(call.endpoint);
            } catch (any e) {
                var at = arrayLen(e.tagContext ?: []) ? " (" & e.tagContext[1].template & ":" & e.tagContext[1].line & ")" : "";
                throw(type = "moopa_test.endpoint_failed", message = "#call.endpoint# of #call.address# failed: " & e.message & " " & (e.detail ?: "") & at);
            }
            // What the page reads is JSON, so a struct goes through it too.
            var answer = isSimpleValue(content) ? content : serializeJSON(content);
            if (isJSON(answer)) answer = deserializeJSON(answer);
            var status = getPageContext().getResponse().getStatus();
            if (status >= 400) throw(type = "moopa_test.refused", errorcode = status, message = isStruct(answer) && len(answer.error ?: "") ? answer.error : "refused with status #status# and no message");
            return answer;
        });
    }

    // Whether Moopa's access check lets this person use the endpoint. It doesn't run it.
    function mayUse(required string address, required string endpoint, required string as, boolean sysadmin = false) {
        var call = arguments;
        return _asRequest(arguments.address, arguments.endpoint, arguments.as, {}, arguments.sysadmin, function(found) {
            return application.service.moo_route.checkAccess(found, call.endpoint);
        });
    }

    // Runs work(found route) with the scopes a new request has, then puts back the ones there were.
    function _asRequest(required string address, required string endpoint, required string as, required struct data, required boolean sysadmin, required function work) {
        // The threads of together() share these scopes, so two calls at once would each see the other's.
        var busy = false;
        lock name="moopa_test_call" type="exclusive" timeout="10" {
            busy = moopaTest.calling;
            moopaTest.calling = true;
        }
        if (busy) throw(type = "moopa_test.endpoint_failed", message = "One endpoint at a time: a file has one request, url and session. For a race, let SQL be the other side.");
        var was = { "request": structCopy(request), "url": structCopy(url), "auth": session.auth ?: "" };
        try {
            if (!structKeyExists(application, "stStaticRoutes")) application.service.moo_route.initializeRoutesIntoApplicationScope();
            var route = listFirst(arguments.address, "?");
            var found = application.service.moo_route.parseRoute(route);
            if (structIsEmpty(found.stRoute) || !structKeyExists(found.stRoute.endpoints, arguments.endpoint)) {
                throw(type = "moopa_test.endpoint_failed", message = "Hub has no endpoint #arguments.endpoint# at #route#");
            }
            structClear(request);
            structClear(url);
            structDelete(session, "auth");
            if (len(arguments.as)) {
                // The person was signed in already, as far as the page knows, so the sign-in history doesn't gain a row.
                var signins = one("SELECT COALESCE(string_agg(id::text, ','), '') AS ids FROM moo_login_log").ids;
                application.service.moo_profile.login(profile_id = arguments.as, auto_login = true, is_sysadmin = arguments.sysadmin);
                queryExecute("DELETE FROM moo_login_log WHERE NOT (id::text = ANY (string_to_array(?, ',')))", [{ "value": signins, "cfsqltype": "varchar" }]);
            }
            url.route = route;
            for (var pair in listToArray(listRest(arguments.address, "?"), "&")) url[urlDecode(listFirst(pair, "="))] = urlDecode(listRest(pair, "="));
            request["data"] = duplicate(arguments.data);
            return arguments.work(found);
        } finally {
            structClear(request);
            structAppend(request, was.request);
            structClear(url);
            structAppend(url, was.url);
            structDelete(session, "auth");
            if (isStruct(was.auth)) session.auth = was.auth;
            moopaTest.calling = false;
        }
    }

    // The first row a statement answers. Each ? takes the next value, as text.
    function one(required string sql, array values = []) {
        var rows = queryExecute(arguments.sql, arguments.values.map(function(v) { return { "value": arguments.v, "cfsqltype": "varchar" }; }), { "returntype": "array" });
        if (!arrayLen(rows)) throw(message = "No row: " & arguments.sql);
        return rows[1];
    }

    // count("SELECT count(*) FROM orders WHERE state = ?", ["open"])
    function count(required string sql, array values = []) {
        return one("SELECT (" & arguments.sql & ")::int AS n", arguments.values).n;
    }

    // Runs work(n) in this many threads that all start at once, and answers what each returned, or { error }.
    // Every thread waits at one database lock until all have arrived, so they really do overlap.
    function together(required numeric sends, required function work) {
        var names = [];
        var results = [];
        var ticket = "gate" & replace(createUUID(), "-", "", "all");
        var arrived = 0;
        transaction {
            queryExecute("SELECT pg_advisory_xact_lock(hashtext(?))", [{ "value": ticket, "cfsqltype": "varchar" }]);
            for (var n = 1; n <= arguments.sends; n++) {
                var threadName = ticket & n;
                arrayAppend(names, threadName);
                thread name="#threadName#" action="run" n="#n#" ticket="#ticket#" job="#arguments.work#" {
                    try {
                        queryExecute("SELECT pg_advisory_lock_shared(hashtext(?))", [{ "value": attributes.ticket, "cfsqltype": "varchar" }]);
                        thread.answer = attributes.job(attributes.n);
                    } catch (any e) {
                        thread.answer = { "error": e.message & " " & (e.detail ?: "") };
                    }
                }
            }
            var until = getTickCount() + 10000;
            while (arrived < arguments.sends && getTickCount() < until) {
                arrived = one("SELECT count(*)::int AS n FROM pg_locks WHERE locktype = 'advisory' AND NOT granted AND mode = 'ShareLock' AND database = (SELECT oid FROM pg_database WHERE datname = current_database())").n;
                if (arrived < arguments.sends) sleep(10);
            }
        }
        for (var name in names) {
            thread action="join" name="#name#";
            arrayAppend(results, cfthread[name].answer ?: { "error": "no answer from the thread" });
        }
        if (arrived != arguments.sends) throw(message = "together() started #arrived# of #arguments.sends# threads at once, so the race didn't happen.");
        return results;
    }

    function _same(required any a, required any b) {
        if (isSimpleValue(arguments.a) && isSimpleValue(arguments.b)) {
            // Text such as 0012 is a code, not the number 12.
            var isCode = reFind("^0[0-9]", arguments.a & "") || reFind("^0[0-9]", arguments.b & "");
            if (!isCode && isNumeric(arguments.a) && isNumeric(arguments.b)) return arguments.a == arguments.b;
            return compare(arguments.a & "", arguments.b & "") == 0;
        }
        if (isArray(arguments.a) && isArray(arguments.b)) {
            if (arrayLen(arguments.a) != arrayLen(arguments.b)) return false;
            for (var i = 1; i <= arrayLen(arguments.a); i++) if (!_same(arguments.a[i], arguments.b[i])) return false;
            return true;
        }
        if (isStruct(arguments.a) && isStruct(arguments.b)) {
            if (structCount(arguments.a) != structCount(arguments.b)) return false;
            for (var key in arguments.a) if (!structKeyExists(arguments.b, key) || !_same(arguments.a[key], arguments.b[key])) return false;
            return true;
        }
        return false;
    }

    function _failed(required string label, required any expected, required any found) {
        systemOutput("MOOPA_TEST " & serializeJSON({ "event": "fail", "label": arguments.label, "expected": arguments.expected, "found": arguments.found }), true);
    }
</cfscript>

<!--- The project's own cf_route, as application.cfc calls it but for the access check. --->
<cffunction name="_dispatch" returntype="any" output="false">
    <cfargument name="endpoint" type="string" required="true" />
    <cf_route route="#url.route#" endpoint="#arguments.endpoint#" returnContentVariable="routeContent" ignore_security="true" />
    <cfreturn routeContent />
</cffunction>
