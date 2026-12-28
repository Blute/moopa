<!--- What every server test file can call. Listed in docs/testing.md. --->
<cfscript>
    variables.moopaTest = { "checks": 0 };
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
            return len(e.message) ? e.message : "an error with no message";
        }
        return "";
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
            thread action="join" name="#name#" timeout="60000";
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
