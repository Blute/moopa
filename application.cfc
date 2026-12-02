<cfcomponent displayname="Application" output="true" hint="Handle the application.">



    <cfset THIS.datasource = 'project' />

    <cfset this.tag.cflocation.addtoken = false />

    <!--- How long ?init waits for running requests to finish before it gives up (_reinitialize) --->
    <cfset variables.REINIT_WAIT_SECONDS = 30 />

    <!--- Sessions must be explicitly enabled (CFML spec default is false; Lucee
          installs often enable it admin-side, which masked this). RustCFML
          follows the spec default, so without this no session scope persists
          (memcached is never written) and logins never stick. --->
    <cfset this.sessionManagement = true />

    <!--- Modern local mode: a variable a function assigns without a scope belongs to that call. Moopa is
          written for it. Its libraries, table services and routing objects are single instances every
          request shares, and in classic mode (the engine's default) each unscoped assignment in them lands
          in the component's variables scope, where two requests running the same function overwrite each
          other's values. A project must not set this.localMode itself; OnApplicationStart refuses to start
          in any other mode (_assertModernLocalMode). --->
    <cfset this.localMode = "modern" />

    <cfset this.sessioncookie = {
        secure: true,
        httponly: true,
        samesite: "Lax"
    } />

    <!--- S3 --->
    <!--- TODO: REMOVE THIS BLOCK WHEN WE HAVE SWITCHED TO CLOUDFLARE R2 --->
    <!--- <cfset this.s3.accesskeyid = server.system.environment.S3_accesskeyid />
    <cfset this.s3.awssecretkey = server.system.environment.S3_awssecretkey /> --->

    
    <!--- <cfset this.s3.host = server.system.environment.S3_host /> --->






	<cffunction name="OnApplicationStart" access="public" returntype="boolean" output="true" hint="Fires when the application is first created.">


        <!--- LET THE TEMPLATE KNOW WE HAVE INITIALIZE IN CASE WE WANT TO ALERT THE USER --->
        <cfset request.application_initialized = true />

        <!--- The requests this application is running, which ?init waits for (_requestStarted) --->
        <cfset application.moopa_requests = {} />

        <!---
            App resolution order:
            1. this.moopa_app_name - set by the project Application.cfc pseudo-constructor
               (runs every request), e.g. resolved from the request host. This lets one
               Lucee instance serve several apps, each with its own application scope,
               when this.name is derived from the same resolution.
            2. APP_NAME environment variable - the one-app-per-container default.
        --->
        <cfset application.app_name = trim(this.moopa_app_name ?: (server.system.environment.APP_NAME ?: "")) />
        <cfif NOT len(application.app_name)>
            <cfthrow message="APP_NAME is required. Set APP_NAME to the app directory name under code/apps/ (or set this.moopa_app_name in Application.cfc for host-resolved multi-app runtimes)." />
        </cfif>
        <!--- Refuse to start in classic local mode (docs/local-mode.md) --->
        <cfset _assertModernLocalMode() />
        <!--- Refuse to start with a malformed this.moopa_error_details (docs/errors.md) --->
        <cfset _errorDetailsAudience() />
        <!--- Whether a validated session without a login may open open_to="validated" routes; refuses to start on a non-boolean (docs/route-access.md) --->
        <cfset application.moopa_validated_without_login = _validatedWithoutLogin() />
        <!--- Whether a stay-signed-in device's stay starts again each time it signs the browser back in; refuses to start on a non-boolean (docs/signin.md) --->
        <cfset application.moopa_stay_signed_in_renews = _staySignedInRenews() />
        <!--- How many days a stay-signed-in device lasts; refuses to start on anything but a whole number from 1 to 400 (docs/signin.md) --->
        <cfset application.moopa_stay_signed_in_days = _staySignedInDays() />
        <!--- Whether approving a sign-in for an email with no profile in this app makes one; refuses to start on a non-boolean (docs/signin.md) --->
        <cfset application.moopa_signin_creates_profiles = _signinCreatesProfiles() />
        <!--- Where Moopa's static files are served, and under which names; refuses to start on a bad path (docs/design.md) --->
        <cfset application.moopa_static = createObject("component", "/moopa/internal/static/static_files").init(
            root = expandPath("/moopa/static"),
            anonymous_path = _anonymousStaticPath(),
            development = (server.system.environment.APP_ENVIRONMENT ?: "") EQ "development"
        ) />
        <!--- Hub always serves Moopa's own System routes and menu (/sysadmin) from the framework; no other app does, and no project may define them. --->
        <cfset application.system_routes = (application.app_name EQ "hub") />
        <cfset application.moopa_packages = _getMoopaPackages() />
        <cfset application.path = {} />
        <cfloop array="#application.moopa_packages#" item="local.package">
            <cfset application.path[local.package.name] = expandPath(local.package.path) />
        </cfloop>

        <cfset application.lib = {} />


        <cfset _setupLibs() />
        <!--- A schema preview (?deploy) is worked out here, before anything that reads a table the database may not
              have yet. Starting carries on as usual: OnRequestStart answers the preview once the application has
              started, and OnError answers it when starting fails, so a Hub whose database is behind can still say
              what it needs. --->
        <cfif _schemaPreviewRequested()>
            <cfset request.moopa_schema_preview = _schemaPreview() />
        </cfif>
        <!--- The project's check that a validated session without a login is still valid; refuses to start on a bad name (docs/route-access.md) --->
        <cfset application.moopa_validated_session_check = _validatedSessionCheck() />
        <cfset _setupControls() />
        <cfset _setupServices() />
        <!--- <cfset application.lib.db.getService("moo_route").initializeRoutesIntoApplicationScope() /> --->

        <cfset application.service.moo_route.initializeRoutesIntoApplicationScope() />

        <!--- Signed-asset settings from the hosting's environment, when the database has none yet --->
        <cfset application.lib.cloudflare.seedSettingsFromEnvironment() />

        <cfset _setupNavs() />
        <!--- The System menu: Moopa's own pages, shown to sysadmins after the app's navs, below a dividing line --->
        <cfset application.system_menu = application.system_routes ? deserializeJSON(fileRead(expandPath("/moopa/sysadmin_nav.json"))) : [] />



		<cfreturn true />

	</cffunction>



	<cffunction name="OnSessionStart" access="public" returntype="void" output="false" hint="Fires when the session is first created.">
		<!--- Call the main farcry Application.cfc --->

        <!--- Return out. --->
		<cfreturn />

	</cffunction>


	<cffunction name="OnRequestStart" access="public" returntype="boolean" output="true" hint="Fires at first part of page processing.">
		<cfargument name="TargetPage" type="string" required="true" />



		<cfset var bReturn = true />

        <!--- The home page's route is / (OnRequest, docs/routing.md); set here too, so the restart redirect
              and the running-request record below name the route that will run, not a visitor's ?route= --->
        <cfif replace(arguments.TargetPage, "\", "/", "all") EQ "/index.cfm">
            <cfset url.route = "/" />
        </cfif>


        <!--- The schema preview the request that started the application asked for (OnApplicationStart). This
              request isn't counted yet, so ending it here leaves nothing for ?init to wait for. --->
        <cfif structKeyExists(request, "moopa_schema_preview")>
            <cfset _writeSchemaPreview(request.moopa_schema_preview) />
        </cfif>

        <!--- While ?init waits to restart the application, new requests are sent to /restarting/ --->
        <cfif NOT _requestStarted()>
            <cflocation url="/restarting/index.html?redirect=#encodeForURL(_localPath(url.route ?: '/'))#" />
        </cfif>

		<!--- Return out. --->
		<cfreturn bReturn />

	</cffunction>


	<cffunction name="OnRequest" access="public" returntype="void" output="true" hint="Fires after pre page processing is complete.">

        <cfargument name="TargetPage" type="string" required="true" />

        <!--- No page at all: RustCFML running inline code from the web root (the image's start-up
              extension check, `rustcfml -c ...`). There is nothing to serve, and including an empty
              path would read this folder and log a 500 on every container start. --->
        <cfif NOT len(arguments.TargetPage)>
            <cfreturn />
        </cfif>

        <cfset local.targetPage = replace(arguments.TargetPage, "\", "/", "all") />

        <!--- Moopa's two ways in, matched exactly: a page elsewhere that happens to be named index.cfm or
              _moopa.cfm is not one. The route is the request's path, never a ?route= the visitor chose, so
              the path that anything in front of the app sees is the route that runs (docs/routing.md). --->
        <cfif local.targetPage EQ "/index.cfm">
            <!--- The web root's index.cfm is the home page: the server serves it for "/" --->
            <cfset url.route = "/" />
            <cfset _moopa() />
        <cfelseif local.targetPage EQ "/_moopa.cfm">
            <!--- The engine's fallback (server.fallback in .cfconfig.json) runs _moopa.cfm for every path
                  that isn't a file, with the path as url.route --->
            <cfparam name="url.route" default="/" />
            <cfset _moopa() />
        <cfelse>
            <!--- OTHERWISE WE ARE OUTSIDE THE MOOPA FRAMEWORK --->
            <cfinclude template="#arguments.TargetPage#" />
        </cfif>

		<!--- Return out. --->
		<cfreturn />

	</cffunction>


	<!---
        A request leaves by one of three doors: OnRequestEnd when it runs to the end, onAbort when
        it stops at a cfabort or cflocation (every endpoint does), OnError when it throws. Each marks
        it finished for ?init. A project overriding OnRequestEnd or onAbort calls super; one
        changing error pages overrides handleError, never OnError.
    --->
	<cffunction name="OnRequestEnd" access="public" returntype="void" output="true" hint="Fires after the page processing is complete.">

        <cfset _requestFinished() />

		<!--- Return out. --->
		<cfreturn />

	</cffunction>


	<cffunction name="onAbort" access="public" returntype="void" output="false" hint="Fires when a request stops at a cfabort or cflocation, in place of OnRequestEnd. It writes nothing, so a response ends where cfabort stopped it.">
		<cfargument name="TargetPage" type="string" required="false" default="" />

        <cfset _requestFinished() />

	</cffunction>


	<cffunction name="OnSessionEnd" access="public" returntype="void" output="false" hint="Fires when the session is terminated.">
		<cfargument name="SessionScope" type="struct" required="true" />
		<cfargument name="ApplicationScope" type="struct" required="false" default="#StructNew()#" />

		<!--- Return out. --->
		<cfreturn />

	</cffunction>


	<cffunction name="OnApplicationEnd" access="public" returntype="void" output="false" hint="Fires when the application is terminated.">
		<cfargument name="ApplicationScope" type="struct" required="false" default="#StructNew()#" />

		<!--- Return out. --->
		<cfreturn />

	</cffunction>


	<cffunction name="OnError" access="public" returntype="void" output="true" hint="Fires when an exception occures that is not caught by a try/catch: answers it with handleError, then marks the request finished for ?init. A project changes how errors are answered by overriding handleError, not this.">
		<cfargument name="Exception" type="any" required="true" />
		<cfargument name="EventName" type="string" required="false" default="" />

        <cftry>
            <cfset handleError(argumentCollection = arguments) />
            <cffinally>
                <cfset _requestFinished() />
            </cffinally>
        </cftry>

        <!--- The application failed to start on a request for the schema preview, which was worked out first: the
              preview replaces Moopa's error page. The engine still answers 500, adding its own note of the failure. --->
        <cfif structKeyExists(request, "moopa_schema_preview")>
            <cfset _writeSchemaPreview(request.moopa_schema_preview) />
        </cfif>

	</cffunction>


	<cffunction name="handleError" access="private" returntype="void" output="true" hint="Answers an uncaught error: Moopa's 500 page, logged to the Error Log. A project overrides this to answer some errors its own way, calling super.handleError for the rest.">
		<cfargument name="Exception" type="any" required="true" />
		<cfargument name="EventName" type="string" required="false" default="" />

        <cfset _get500(arguments.Exception, arguments.EventName) />

	</cffunction>



    <!---
        RE-INITIALISING (?init). Restarting the application is allowed only in development (bare
        ?init, so local tooling keeps working), to a sysadmin signed in to this app, through req()
        (a POST carrying X-Fetch-Request, which a cross-site page cannot send), or to an operator
        POSTing the init key (PROJECT_INIT_KEY) in the X-Moopa-Init-Key header. The key is never
        read from the query string, which lands in access logs. Anything else is refused with 403.

        Stopping the application empties its scope under any request still running, whose next
        application.lib lookup then fails. So ?init first sends new requests to /restarting/, then
        waits for the requests already running to finish (REINIT_WAIT_SECONDS at most) and stops
        the application only when none is left. When some are still running at the end of the wait,
        the application isn't stopped: ?init answers 503 naming them, and requests flow again.
    --->
    <cffunction name="_reinitialize" access="private" returntype="void" output="true" hint="Answers a ?init request: restarts the application when _reinitAllowed says so, else refuses with 403. A GET is answered with a redirect back to the page, a POST with JSON.">
        <cfset var isFetch = (getHttpRequestData().headers["X-Fetch-Request"] ?: "") EQ "true" />

        <cfif NOT _reinitAllowed()>
            <cfheader statuscode="403" statustext="Forbidden" />
            <cfheader name="Cache-Control" value="no-store" />
            <cfif isFetch>
                <cfcontent type="application/json" reset="true" />
                <cfoutput>#serializeJSON({ "success": false, "error": "Only a sysadmin can re-initialise the application.", "status": 403 })#</cfoutput>
            <cfelse>
                <cfcontent type="text/plain" reset="true" />
                <cfoutput>Re-initialising the application needs a sysadmin or the init key.</cfoutput>
            </cfif>
            <cfabort />
        </cfif>

        <!--- Requests arriving from here on are sent to /restarting/ (OnRequestStart). Only the
              first ?init to set the flag restarts the application: another that got in alongside
              it is told a restart is under way, and ends, so the first isn't left waiting for it. --->
        <cfset var restarting = false />
        <cflock name="#_requestsLockName()#" type="exclusive" timeout="5">
            <cfif NOT (application.about_to_initialize ?: false)>
                <cfset application.about_to_initialize = true />
                <cfset restarting = true />
            </cfif>
        </cflock>
        <cfif NOT restarting>
            <cfset _answerAlreadyRestarting(isFetch) />
        </cfif>

        <cfset var running = [] />
        <cftry>
            <cfset running = _waitForRequests(variables.REINIT_WAIT_SECONDS) />

            <cfcatch>
                <!--- The application is still running: stop sending requests to /restarting/ --->
                <cfset _stopRestarting() />
                <cfrethrow />
            </cfcatch>
        </cftry>
        <cfif arrayLen(running)>
            <cfset _stopRestarting() />
            <cfset _refuseReinit(running, isFetch) />
        </cfif>

        <cftry>
            <cfset applicationStop() />

            <cfcatch>
                <!--- The application is still running: stop sending requests to /restarting/ --->
                <cfset _stopRestarting() />
                <cfrethrow />
            </cfcatch>
        </cftry>

        <!--- The application this request was counted in is gone. Nothing is left to mark it
              finished in, and on Lucee touching the application scope from here on would register
              an empty one that never runs onApplicationStart, so onAbort must find nothing to do. --->
        <cfset structDelete(request, "moopa_request_id") />

        <cfif cgi.request_method EQ "POST">
            <cfheader name="Cache-Control" value="no-store" />
            <cfcontent type="application/json" reset="true" />
            <cfoutput>#serializeJSON({ "success": true })#</cfoutput>
            <cfabort />
        </cfif>

        <cflocation url="#_localPath(url.route ?: '/')#" addtoken="false" />
    </cffunction>


    <cffunction name="_requestsLockName" access="private" returntype="string" output="false" hint="The lock over this application's running requests (application.moopa_requests) and its about_to_initialize flag.">
        <cfreturn "moopa_requests_" & (this.name ?: "") />
    </cffunction>


    <cffunction name="_requestStarted" access="private" returntype="boolean" output="false" hint="Counts this request as running, for ?init to wait for, and returns true; or returns false, counting nothing, while ?init is waiting to restart the application. Counting and the flag's check happen under one lock, so ?init either sees this request running or this request sees it waiting, never neither.">
        <cflock name="#_requestsLockName()#" type="exclusive" timeout="5">
            <cfif application.about_to_initialize ?: false>
                <cfreturn false />
            </cfif>
            <!--- Made at start; an application that was running before this code was deployed has none yet --->
            <cfif NOT structKeyExists(application, "moopa_requests")>
                <cfset application.moopa_requests = {} />
            </cfif>
            <cfset request.moopa_request_id = createUUID() />
            <cfset application.moopa_requests[request.moopa_request_id] = {
                "path": url.route ?: cgi.script_name,
                "started": getTickCount()
            } />
        </cflock>
        <cfreturn true />
    </cffunction>


    <cffunction name="_requestFinished" access="private" returntype="void" output="false" hint="Stops counting this request as running. Called from each way a request ends (OnRequestEnd, onAbort, OnError); once is enough, and a request never counted (sent to /restarting/) has nothing to do.">
        <cfif NOT structKeyExists(request, "moopa_request_id")>
            <cfreturn />
        </cfif>
        <cflock name="#_requestsLockName()#" type="exclusive" timeout="5">
            <cfif structKeyExists(application, "moopa_requests")>
                <cfset structDelete(application.moopa_requests, request.moopa_request_id) />
            </cfif>
        </cflock>
        <cfset structDelete(request, "moopa_request_id") />
    </cffunction>


    <cffunction name="_waitForRequests" access="private" returntype="array" output="false" hint="Waits up to the given seconds for every running request but this one to finish. Returns those still running when it stops waiting, each { path, seconds }: an empty array once none is left.">
        <cfargument name="seconds" type="numeric" required="true" />

        <cfset var deadline = getTickCount() + arguments.seconds * 1000 />
        <cfset var running = [] />
        <cfset var id = "" />

        <cfloop condition="true">
            <cfset running = [] />
            <cflock name="#_requestsLockName()#" type="readonly" timeout="5">
                <cfloop collection="#application.moopa_requests ?: {}#" item="id">
                    <cfif id NEQ (request.moopa_request_id ?: "")>
                        <cfset arrayAppend(running, {
                            "path": application.moopa_requests[id].path,
                            "seconds": int((getTickCount() - application.moopa_requests[id].started) / 1000)
                        }) />
                    </cfif>
                </cfloop>
            </cflock>
            <cfif NOT arrayLen(running) OR getTickCount() GTE deadline>
                <cfreturn running />
            </cfif>
            <cfsleep time="100" />
        </cfloop>
    </cffunction>


    <cffunction name="_stopRestarting" access="private" returntype="void" output="false" hint="Lets requests through again after an ?init that didn't stop the application.">
        <cflock name="#_requestsLockName()#" type="exclusive" timeout="5">
            <cfset application.about_to_initialize = false />
        </cflock>
    </cffunction>


    <cffunction name="_answerAlreadyRestarting" access="private" returntype="void" output="true" hint="Answers an ?init that arrived while another was already restarting the application: a GET goes to /restarting/ as any request then does; a POST gets 409 JSON saying a restart is under way.">
        <cfargument name="isFetch" type="boolean" required="true" />

        <cfif arguments.isFetch OR cgi.request_method EQ "POST">
            <cfheader statuscode="409" statustext="Conflict" />
            <cfheader name="Cache-Control" value="no-store" />
            <cfcontent type="application/json" reset="true" />
            <cfoutput>#serializeJSON({ "success": false, "error": "The application is already restarting.", "status": 409 })#</cfoutput>
            <cfabort />
        </cfif>
        <cflocation url="/restarting/index.html?redirect=#encodeForURL(_localPath(url.route ?: '/'))#" addtoken="false" />
    </cffunction>


    <cffunction name="_refuseReinit" access="private" returntype="void" output="true" hint="Answers a ?init that waited REINIT_WAIT_SECONDS and still found requests running: 503, naming them, and the application left running.">
        <cfargument name="running" type="array" required="true" />
        <cfargument name="isFetch" type="boolean" required="true" />

        <cfset var names = [] />
        <cfloop array="#arguments.running#" item="local.one">
            <cfset arrayAppend(names, "#local.one.path# (#local.one.seconds# s)") />
        </cfloop>
        <cfset var message = "The application wasn't restarted: after #variables.REINIT_WAIT_SECONDS# seconds, #arrayLen(arguments.running)# request#arrayLen(arguments.running) EQ 1 ? ' is' : 's are'# still running: #arrayToList(names, ', ')#. Try again once they finish." />

        <cfheader statuscode="503" statustext="Service Unavailable" />
        <cfheader name="Cache-Control" value="no-store" />
        <cfif arguments.isFetch OR cgi.request_method EQ "POST">
            <cfcontent type="application/json" reset="true" />
            <cfoutput>#serializeJSON({ "success": false, "error": message, "status": 503 })#</cfoutput>
        <cfelse>
            <cfcontent type="text/plain" reset="true" />
            <cfoutput>#message#</cfoutput>
        </cfif>
        <cfabort />
    </cffunction>


    <cffunction name="_reinitAllowed" access="private" returntype="boolean" output="false" hint="Whether this request may restart the application: always in development; otherwise only a POST, carrying the init key or made through req() by a sysadmin signed in to this app.">
        <cfset var headers = getHttpRequestData().headers />

        <cfif compare(server.system.environment.APP_ENVIRONMENT ?: "", "development") EQ 0>
            <cfreturn true />
        </cfif>

        <cfif cgi.request_method NEQ "POST">
            <cfreturn false />
        </cfif>

        <cfif len(headers["X-Moopa-Init-Key"] ?: "")>
            <cfreturn application.lib.core.isInitKey(headers["X-Moopa-Init-Key"]) />
        </cfif>

        <cfif (headers["X-Fetch-Request"] ?: "") NEQ "true">
            <cfreturn false />
        </cfif>

        <!--- The same session checks the route access policy makes before its sysadmin bypass --->
        <cfreturn application.lib.auth.isLoggedIn()
            AND (session.auth.profile.app_name ?: "") EQ application.app_name
            AND application.lib.auth.isSysAdmin() />
    </cffunction>


    <cffunction name="_assertModernLocalMode" access="private" returntype="void" output="false" hint="Checks what the engine does, not what was configured: runs a function that assigns a variable without a scope, and throws moopa.config.classicLocalMode when that variable reached this component's variables scope. OnApplicationStart calls it so the app does not start in classic local mode.">
        <cfset _localModeProbe() />

        <cfif structKeyExists(variables, "moopa_local_mode_probe")>
            <cfset structDelete(variables, "moopa_local_mode_probe") />
            <cfthrow type="moopa.config.classicLocalMode"
                message="Moopa needs modern local mode, and this application is running in classic local mode."
                detail="moopa.application sets this.localMode to modern. Remove any this.localMode from the project's Application.cfc, and run an engine that supports it." />
        </cfif>
    </cffunction>


    <cffunction name="_localModeProbe" access="private" returntype="void" output="false" hint="Assigns one variable without a scope, for _assertModernLocalMode to look for. The missing scope is the point: do not add one.">
        <cfset moopa_local_mode_probe = true />
    </cffunction>


    <cffunction name="_errorDetailsAudience" access="private" returntype="string" output="false" hint="Who may see an error's details in this environment (APP_ENVIRONMENT, production when unset): everyone, sysadmin or nobody, from this.moopa_error_details. An environment it doesn't name, or no setting, is sysadmin. Throws moopa.config.invalidErrorDetails when the setting isn't a struct of those values; onApplicationStart calls it so a bad setting stops the app starting.">
        <cfset var setting = this.moopa_error_details ?: {} />
        <cfset var environment = "" />

        <cfif NOT isStruct(setting)>
            <cfthrow type="moopa.config.invalidErrorDetails"
                message="this.moopa_error_details must be a struct of APP_ENVIRONMENT names to everyone, sysadmin or nobody." />
        </cfif>
        <cfloop collection="#setting#" item="environment">
            <cfif NOT isSimpleValue(setting[environment]) OR NOT listFind("everyone,sysadmin,nobody", setting[environment])>
                <cfthrow type="moopa.config.invalidErrorDetails"
                    message="this.moopa_error_details.#environment# must be everyone, sysadmin or nobody." />
            </cfif>
        </cfloop>

        <cfset environment = server.system.environment.APP_ENVIRONMENT ?: "production" />
        <cfreturn structKeyExists(setting, environment) ? setting[environment] : "sysadmin" />
    </cffunction>


    <cffunction name="_anonymousStaticPath" access="private" returntype="string" output="false" hint="The path Moopa serves its static files at under content-hash names, from this.moopa_anonymous_static_path (/_ui), or empty when unset, which serves them at /_moopa/static/ under their own names. Throws moopa.config.invalidAnonymousStaticPath when the setting isn't a path of plain segments, or names a folder of the web root (which the web server would answer instead); onApplicationStart calls it so a bad setting stops the app starting.">
        <cfset var setting = this.moopa_anonymous_static_path ?: "" />

        <cfif NOT isSimpleValue(setting) OR (len(setting) AND NOT reFind("^(/[A-Za-z0-9_-]+)+$", setting))>
            <cfthrow type="moopa.config.invalidAnonymousStaticPath"
                message="this.moopa_anonymous_static_path must be a path of plain segments with no trailing slash, such as /_ui." />
        </cfif>
        <cfif len(setting) AND directoryExists(expandPath(setting))>
            <cfthrow type="moopa.config.invalidAnonymousStaticPath"
                message="this.moopa_anonymous_static_path is #setting#, a folder of the web root, which the web server answers before Moopa sees the request. Choose a path nothing else uses." />
        </cfif>
        <cfreturn setting />
    </cffunction>


    <cffunction name="_validatedWithoutLogin" access="private" returntype="boolean" output="false" hint="Whether open_to=validated routes are open to a session that is validated (application.lib.auth.isValidated()) with a profile in this app but isn't logged in, from this.moopa_validated_without_login. No setting is false. Throws moopa.config.invalidValidatedWithoutLogin when the setting isn't true or false; onApplicationStart calls it so a bad setting stops the app starting.">
        <cfset var setting = this.moopa_validated_without_login ?: false />

        <cfif NOT isSimpleValue(setting) OR NOT listFindNoCase("true,false", setting)>
            <cfthrow type="moopa.config.invalidValidatedWithoutLogin"
                message="this.moopa_validated_without_login must be true or false." />
        </cfif>
        <cfreturn setting EQ true />
    </cffunction>


    <cffunction name="_staySignedInRenews" access="private" returntype="boolean" output="false" hint="Whether a stay-signed-in device's days (this.moopa_stay_signed_in_days) start again each time it signs the browser back in (application.lib.signin_device.renew, after the sign-in succeeds), from this.moopa_stay_signed_in_renews. No setting is false: a stay lasts its days from the sign-in that made it. Throws moopa.config.invalidStaySignedInRenews when the setting isn't true or false; onApplicationStart calls it so a bad setting stops the app starting.">
        <cfset var setting = this.moopa_stay_signed_in_renews ?: false />

        <cfif NOT isSimpleValue(setting) OR NOT listFindNoCase("true,false", setting)>
            <cfthrow type="moopa.config.invalidStaySignedInRenews"
                message="this.moopa_stay_signed_in_renews must be true or false." />
        </cfif>
        <cfreturn setting EQ true />
    </cffunction>


    <cffunction name="_staySignedInDays" access="private" returntype="numeric" output="false" hint="How many days a stay-signed-in device lasts (application.lib.signin_device), from this.moopa_stay_signed_in_days: a whole number from 1 to 400 (browsers cap a cookie's life at 400 days). No setting is 30. Throws moopa.config.invalidStaySignedInDays otherwise; onApplicationStart calls it so a bad setting stops the app starting.">
        <cfset var setting = this.moopa_stay_signed_in_days ?: 30 />

        <cfif NOT isSimpleValue(setting) OR NOT reFind("^[0-9]{1,3}$", trim(setting)) OR val(setting) LT 1 OR val(setting) GT 400>
            <cfthrow type="moopa.config.invalidStaySignedInDays"
                message="this.moopa_stay_signed_in_days must be a whole number of days from 1 to 400." />
        </cfif>
        <cfreturn val(setting) />
    </cffunction>


    <cffunction name="_signinCreatesProfiles" access="private" returntype="boolean" output="false" hint="Whether approving a sign-in (an emailed link, or Continue with Google) for an email with no profile in this app makes that profile, from this.moopa_signin_creates_profiles: for an app anyone may join, such as a shop. No setting is false: only a profile that already exists can sign in (and the hub's configured sysadmins). Throws moopa.config.invalidSigninCreatesProfiles when the setting isn't true or false; onApplicationStart calls it so a bad setting stops the app starting.">
        <cfset var setting = this.moopa_signin_creates_profiles ?: false />

        <cfif NOT isSimpleValue(setting) OR NOT listFindNoCase("true,false", setting)>
            <cfthrow type="moopa.config.invalidSigninCreatesProfiles"
                message="this.moopa_signin_creates_profiles must be true or false." />
        </cfif>
        <cfreturn setting EQ true />
    </cffunction>


    <cffunction name="_validatedSessionCheck" access="private" returntype="string" output="false" hint="The project's check that a session validated without a login is still valid, from this.moopa_validated_session_check: a lib.method name (application.lib.<lib>.<method>(auth = session.auth), returning true or false), or empty when unset. Throws moopa.config.invalidValidatedSessionCheck when it isn't a lib.method name, names no public method of a loaded lib, or is set without this.moopa_validated_without_login; onApplicationStart calls it, after the libs load, so a bad setting stops the app starting.">
        <cfset var setting = this.moopa_validated_session_check ?: "" />
        <cfset var lib_name = "" />
        <cfset var method_name = "" />

        <cfif NOT isSimpleValue(setting) OR (len(setting) AND NOT reFind("^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$", setting))>
            <cfthrow type="moopa.config.invalidValidatedSessionCheck"
                message="this.moopa_validated_session_check must name a lib method as lib.method, such as auth.checkValidatedSession." />
        </cfif>
        <cfif NOT len(setting)>
            <cfreturn "" />
        </cfif>
        <cfif NOT (application.moopa_validated_without_login ?: false)>
            <cfthrow type="moopa.config.invalidValidatedSessionCheck"
                message="this.moopa_validated_session_check is only used with this.moopa_validated_without_login = true." />
        </cfif>
        <cfset lib_name = listFirst(setting, ".") />
        <cfset method_name = listLast(setting, ".") />
        <cfif NOT structKeyExists(application.lib, lib_name) OR NOT structKeyExists(application.lib[lib_name], method_name)>
            <cfthrow type="moopa.config.invalidValidatedSessionCheck"
                message="this.moopa_validated_session_check names application.lib.#setting#, which isn't a public method of a loaded lib." />
        </cfif>
        <cfreturn setting />
    </cffunction>


    <cffunction name="_checkValidatedSession" access="private" returntype="void" output="true" hint="With this.moopa_validated_without_login on, checks at most once a minute that a session validated without a login (isValidated(), a profile in this app, not logged in) is still valid: by its stay-signed-in device when it has one, else by the project's this.moopa_validated_session_check. A failed check ends the session's auth, as a failed device check ends a login. With neither a device nor a check, the session is kept: the project owns its lifetime.">
        <cfset var check = application.moopa_validated_session_check ?: "" />
        <cfset var by_device = len(session.auth.device_id ?: "") GT 0 />
        <cfset var still_valid = true />

        <cfif NOT (application.moopa_validated_without_login ?: false)
              OR application.lib.auth.isLoggedIn()
              OR NOT len(application.app_name ?: "")
              OR (session.auth.profile.app_name ?: "") NEQ application.app_name
              OR dateDiff("s", session.auth.validated_checked_at ?: createDateTime(2000, 1, 1, 0, 0, 0), now()) LT 60
              OR NOT application.lib.auth.isValidated()>
            <cfreturn />
        </cfif>

        <cfif by_device>
            <cfset still_valid = application.lib.signin_device.isLive(session.auth.device_id) />
        <cfelseif len(check)>
            <cfset still_valid = invoke(application.lib[listFirst(check, ".")], listLast(check, "."), { auth: session.auth }) />
            <cfif isNull(still_valid) OR NOT isBoolean(still_valid)>
                <cfthrow type="moopa.config.invalidValidatedSessionCheck"
                    message="application.lib.#check# must return true or false." />
            </cfif>
        </cfif>

        <cfif still_valid>
            <cfset session.auth.validated_checked_at = now() />
        <cfelse>
            <cfset structDelete(session, "auth") />
            <cfif by_device>
                <cfset application.lib.signin_device.clearCookie() />
            </cfif>
        </cfif>
    </cffunction>


    <cffunction name="_showErrorDetail" access="private" returntype="boolean" output="false" hint="Whether an error's details (message, stack, exception) may be shown, as this.moopa_error_details allows in this environment: to everyone, to nobody, or (the default) to a sysadmin signed in to this app. False when the setting is malformed, or the session can't be read for a sysadmin, since the error may be the session's.">
        <cftry>
            <cfset local.audience = _errorDetailsAudience() />
            <cfif local.audience EQ "everyone">
                <cfreturn true />
            </cfif>
            <cfif local.audience EQ "nobody">
                <cfreturn false />
            </cfif>
            <cfreturn application.lib.auth.isLoggedIn()
                AND (session.auth.profile.app_name ?: "") EQ application.app_name
                AND application.lib.auth.isSysAdmin() />
            <cfcatch>
                <cfreturn false />
            </cfcatch>
        </cftry>
    </cffunction>


    <cffunction name="_localPath" access="private" returntype="string" output="false" hint="The path when it is a path on this site (one leading slash, no backslashes or control characters), else /. Keeps redirects built from url.route on this site.">
        <cfargument name="path" type="string" required="true" />

        <cfif left(arguments.path, 1) NEQ "/"
                OR left(arguments.path, 2) EQ "//"
                OR find("\", arguments.path)
                OR reFind("[\x00-\x1F\x7F]", arguments.path)>
            <cfreturn "/" />
        </cfif>

        <cfreturn arguments.path />
    </cffunction>



    <cffunction name="_moopa" access="private" returntype="void" output="true" hint="THIS IS THE MOOPA FRAMEWORK">

        <!--- Moopa's own CSS, JS and fonts (static/), served before anything touches the session or the database --->
        <cfif structKeyExists(application, "moopa_static") AND application.moopa_static.owns(url.route)>
            <cfset _serveStatic(application.moopa_static.lookup(url.route, len(url.v ?: "") GT 0)) />
            <cfreturn />
        </cfif>

        <cfif !structKeyExists(application, "lib")>
            <h1>Application not initialized correctly</h1>
            <cfset applicationStop() /><cfabort>
            <!--- NOT INITIALIZED CORRECTLY --->
        </cfif>


        <cfif url.keyExists("init")>
            <cfset _reinitialize() />
        </cfif>

        <!--- A schema preview (?deploy) on a running application --->
        <cfif _schemaPreviewRequested()>
            <cfset _writeSchemaPreview(_schemaPreview()) />
        </cfif>


        <!--- A session signed in automatically by older code holds its device id as a one-element array (it kept
              a query column, which a session hands back as an array). Sessions outlive a restart, so such a
              session is put right here, before anything reads its device. --->
        <cfif isArray(session.auth.device_id ?: "")>
            <cfset session.auth.device_id = arrayLen(session.auth.device_id) ? session.auth.device_id[1] : "" />
        </cfif>

        <!--- Not signed in, with a stay-signed-in device: sign this browser back in. An expired or missing
              device signs nobody in (application.lib.signin_device.resume, docs/signin.md). --->
        <cfif NOT application.lib.auth.isLoggedIn()>
            <cfset local.device = application.lib.signin_device.resume() />
            <cfif NOT structIsEmpty(local.device)>
                <cfset application.lib.db.getService("moo_profile").login(profile_id=local.device.profile_id, auto_login=true, device_id=local.device.device_id) />
                <!--- this.moopa_stay_signed_in_renews: the stay starts again, once the sign-in has succeeded
                      (a profile that can no longer sign in doesn't keep its device alive) --->
                <cfif (application.moopa_stay_signed_in_renews ?: false) AND application.lib.auth.isLoggedIn()>
                    <cfset application.lib.signin_device.renew(local.device.device_id) />
                </cfif>
            </cfif>
        </cfif>


        <!--- A session signed in before sessions knew their device: take the stay-signed-in cookie's device as its
              own, once, when that device is this person's --->
        <cfif application.lib.auth.isLoggedIn() AND NOT len(session.auth.device_id ?: "") AND len(application.lib.signin_device.cookieValue())
              AND NOT (session.auth.device_adopted ?: false)>
            <cfset session.auth.device_adopted = true />
            <cfif application.lib.signin_device.belongsTo(application.lib.signin_device.cookieValue(), session.auth.profile.id)>
                <cfset session.auth.device_id = application.lib.signin_device.cookieValue() />
            </cfif>
        </cfif>

        <!--- A device signed out from Sign-in activity (/account/signins) ends its session too: a signed-in
              session from a stay-signed-in device checks, at most once a minute, that the device is still there --->
        <cfif application.lib.auth.isLoggedIn() AND len(session.auth.device_id ?: "")
              AND dateDiff("s", session.auth.device_checked_at ?: createDateTime(2000, 1, 1, 0, 0, 0), now()) GTE 60>
            <cfif application.lib.signin_device.isLive(session.auth.device_id)>
                <cfset session.auth.device_checked_at = now() />
            <cfelse>
                <cfset structDelete(session, "auth") />
                <cfset application.lib.signin_device.clearCookie() />
            </cfif>
        </cfif>

        <!--- A session validated without a login (this.moopa_validated_without_login) is checked once a minute
              too: by its device, else by the project's this.moopa_validated_session_check (docs/route-access.md) --->
        <cfset _checkValidatedSession() />


        <!---
        REQUEST['data']
        The Moopa Framework uses request['data'] instead of the form scope.

        The getHTTPRequestData().content method returns the raw HTTP request body as a string, regardless of the content type.
        This means that if the request is sent with a JSON payload or any other non-form format, the data will not be automatically parsed into the request['data'] variable.

        In ColdFusion, the form scope contains the parsed form data from a POST request with a Content-Type of application/x-www-form-urlencoded.
        If the request has a different content type, such as JSON, then the data will not be automatically parsed into the form scope and must be handled separately.

        That's why in the code provided, the request['data'] variable is used to store the request data, whether it's in the form format or in JSON format.
        The code first checks whether the request contains form data and, if not, it assumes that the request contains JSON data and attempts to deserialize it into a ColdFusion structure.
        --->

        <cfset httpRequestData = GetHttpRequestData() />

        <cfset request['data'] = {} />

        <cfif !structIsEmpty(form)>
            <cfset structAppend(request.data, form, true)>
        <cfelse>
            <cfset request_content = ToString(httpRequestData.content) />

            <cfif isJSON(request_content)>
                <cfset structAppend(request.data, deserializeJSON(request_content), true)>
            </cfif>
        </cfif>



        <!------------------------------------------------
        DETERMINE ROUTE STUFF
        -------------------------------------------------->
        <cfset local.endpoint = _requestEndpoint(method = cgi.REQUEST_METHOD, headers = httpRequestData.headers) />

        <!--- PROCESS THE ROUTE --->
        <cf_route route="#url.route#" endpoint="#local.endpoint#" returnContentVariable="routeContent" ignore_security=false />




        <!--- RETURN RESPONSE --->
        <cfcontent reset="true" />


        <cfif isJSON(routeContent)>
            <!---
            JSON
             --->
            <cfcontent type="application/json" reset="true">
            <cfoutput>#routeContent#</cfoutput>
        <cfelseif !IsSimpleValue(routeContent)>
            <!---
            ARRAY OR STRUCT
             --->
            <cfset routeContent = serializeJSON(routeContent) />

            <cfcontent type="application/json" reset="true">
            <cfoutput>#routeContent#</cfoutput>
        <cfelse>
            <!---
            PLAIN TEXT
             --->
            <cfcontent type="text/html" reset="true">
            <cfoutput>#trim(routeContent)#</cfoutput>
        </cfif>
    </cffunction>


    <cffunction name="_requestEndpoint" access="private" returntype="string" output="false" hint="The route endpoint a request runs: its X-Endpoint header, else ?X-Endpoint= in the URL, else its HTTP method. HEAD runs GET (RFC 9110: HEAD is GET without the body), so a page answers a link checker or uptime monitor as it answers a browser; the engine sends GET's status and headers and drops the body.">
        <cfargument name="method" type="string" required="true" hint="The request's HTTP method (cgi.request_method)." />
        <cfargument name="headers" type="struct" required="true" hint="The request's headers (getHttpRequestData().headers)." />

        <cfif structKeyExists(arguments.headers, "X-Endpoint")>
            <cfreturn arguments.headers["X-Endpoint"] />
        </cfif>
        <cfif structKeyExists(url, "X-Endpoint")>
            <cfreturn url["X-Endpoint"] />
        </cfif>
        <cfif arguments.method EQ "HEAD">
            <cfreturn "GET" />
        </cfif>
        <cfreturn arguments.method />
    </cffunction>


    <cffunction name="_serveStatic" access="private" returntype="void" output="true" hint="Answers a request for one of Moopa's static files (application.moopa_static: the System pages' stylesheet, script and vendored libraries) with the file, or a 404. A URL whose content never changes (immutable) is cached for a year.">
        <cfargument name="found" type="struct" required="true" hint="application.moopa_static.lookup(): empty when there is no such file." />

        <cfif structIsEmpty(arguments.found)>
            <cfheader statuscode="404" statustext="Not Found" />
            <cfheader name="Cache-Control" value="no-store" />
            <cfcontent type="text/plain" reset="true" />
            <cfoutput>Not found</cfoutput>
            <cfreturn />
        </cfif>

        <cfheader name="Cache-Control" value="#arguments.found.immutable ? 'public, max-age=31536000, immutable' : 'public, max-age=300'#" />
        <cfheader name="X-Content-Type-Options" value="nosniff" />
        <cfif structKeyExists(arguments.found, "bytes")>
            <cfcontent type="#arguments.found.type#" variable="#arguments.found.bytes#" reset="true" />
        <cfelse>
            <cfcontent type="#arguments.found.type#" file="#arguments.found.file#" reset="true" />
        </cfif>
    </cffunction>





    <cffunction name="_get500" access="private" returntype="void" output="true">

		<cfargument name="Exception" type="any" required="true" />
		<cfargument name="EventName" type="string" required="false" default="" />



        <cfset error_line = "From: Unknown Line" />
        <cfif arrayLen(arguments.Exception.tagContext?:[])>
            <cfset error_line = "#replaceNoCase(arguments.Exception.tagContext[1].template,"/var/www","")#:#arguments.Exception.tagContext[1].line#" />
        </cfif>


        <!--- Redacted auth, request data, url and session, gathered here on the request thread --->
        <cfset error_context = {} />
        <cfif structKeyExists(application, "lib") AND structKeyExists(application.lib, "core")>
            <cfset error_context = application.lib.core.errorLogContext() />
        </cfif>


        <!--- The thread body reads only its attributes: the arguments scope isn't visible inside cfthread on RustCFML --->
        <cfthread Exception="#arguments.Exception#" error_line="#error_line#" error_context="#error_context#">

            <cfset error_data = {
                message = "#attributes.Exception.message#",
                line = "#attributes.error_line#",
                tag = "500 Error",
                exception = "#serializeJSON(attributes.Exception)#"
            } />
            <cfset structAppend(error_data, attributes.error_context, true) />

            <cfset new_error_log = application.lib.db.save(
                    table_name = "moo_error_log",
                    data = error_data,
                    returnFormat="cfml"
                ) />

            <!--- Only send email in production environment --->
            <cfif (server.system.environment.APP_ENVIRONMENT?:'production') EQ 'production'>
                <cfset email_subject = "MOOPA FRAMEWORK 500 ERROR [#dateFormat(now(),'ddd dd-mmm-yyyy')#]"/>

                <cfsavecontent variable="email_body">
                    <cfoutput>
                    #attributes.error_line# <br>
                    #attributes.Exception.message?:''# <br>
                    <a href="#server.system.environment.base_url#/sysadmin/error_log">Error Log</a>
                    </cfoutput>
                </cfsavecontent>

                <cfset result = application.lib.core.sendFrameworkEmail(
                    to = server.system.environment.SYSADMIN_EMAIL,
                    subject = email_subject,
                    html = email_body,
                    tag = "500 Error"
                ) />
            </cfif>

        </cfthread>


        <cfif structKeyExists(getHttpRequestData().headers, "X-Fetch-Request") AND getHttpRequestData().headers["X-Fetch-Request"] EQ "true">


            <cfheader statuscode="500" statustext="Server Error">
            <cfcontent type="application/json" reset="true">


            <!--- The error's details only where this.moopa_error_details allows; anyone else gets the plain message --->
            <cfif _showErrorDetail()>
                <cfset error_response = {
                    error: arguments.Exception.message,
                    line: error_line,
                    exception: arguments.Exception
                } />
                <cfoutput>
                    #serializeJSON(error_response)#
                </cfoutput>
            <cfelse>
                <cfoutput>
                {
                    "error": "An error occurred. It has been logged for the administrators."
                }
                </cfoutput>
            </cfif>

        <cfelse>


            <!--- The status page, by tag name so a project's own moopa_status replaces Moopa's (docs/errors.md);
                  the error's details under it where this.moopa_error_details allows --->
            <cfset local.errorRoute = url.route ?: "" />
            <cfif len(local.errorRoute) AND left(local.errorRoute, 1) NEQ "/"><cfset local.errorRoute = "/" & local.errorRoute /></cfif>
            <cf_moopa_status code="500" route="#local.errorRoute#">
                <cfif _showErrorDetail()>
                    <div class="card">
                        <div class="card-header"><h2 class="card-title"><cfoutput>#encodeForHTML(arguments.exception.message?:'')#</cfoutput></h2></div>
                        <div class="card-body stack-sm">
                            <cfloop array="#arguments.exception.tagContext?:[]#" item="item">
                                <cfoutput><div><code class="code-inline">#encodeForHTML(item.template?:'')#:#encodeForHTML(item.line?:'')#</code></div></cfoutput>
                            </cfloop>
                            <div><cfdump var="#arguments.exception#" label="arguments.exception" expand="false"></div>
                        </div>
                    </div>
                </cfif>
            </cf_moopa_status>
        </cfif>
    </cffunction>



    <cffunction name="_getMoopaPackages" access="private" returntype="array" output="false">
        <cfset var appPath = "/apps/#application.app_name#" />
        <cfset var physicalAppPath = expandPath(appPath) />

        <cfif NOT directoryExists(physicalAppPath)>
            <cfthrow message="APP_NAME '#application.app_name#' does not match an app directory at #appPath#." />
        </cfif>

        <cfreturn [
            { name: "moopa", path: "/moopa", kind: "core" },
            { name: "shared", path: "/shared", kind: "shared" },
            { name: application.app_name, path: appPath, kind: "app", app_name: application.app_name }
        ] />
    </cffunction>


    <cffunction name="_packageLoads" access="private" returntype="boolean" output="false">
        <cfargument name="package" type="struct" required="true" />
        <cfargument name="capability" type="string" required="true" />

        <cfset var packageKind = arguments.package.kind ?: "" />

        <cfif arguments.capability EQ "routes">
            <!--- Core routes are the System pages, which only Hub serves. --->
            <cfreturn listFindNoCase("shared,app", packageKind) GT 0 OR (packageKind EQ "core" AND application.system_routes) />
        </cfif>

        <cfif arguments.capability EQ "navs">
            <!--- Menus are the project's. The System menu is not a nav: it is sysadmin_nav.json, which a layout shows sysadmins below the app's menus. --->
            <cfreturn listFindNoCase("shared,app", packageKind) GT 0 />
        </cfif>

        <cfif listFindNoCase("tables,controls,lib", arguments.capability)>
            <!--- Framework, shared project, and active app tables/controls/libs are globally available. --->
            <cfreturn listFindNoCase("core,shared,app", packageKind) GT 0 />
        </cfif>

        <cfreturn false />
    </cffunction>


    <cffunction name="_packagePrecedence" access="private" returntype="numeric" output="false">
        <cfargument name="package" type="struct" required="true" />

        <cfset var packageKind = arguments.package.kind ?: "" />

        <cfif packageKind EQ "app">
            <cfreturn 30 />
        </cfif>

        <cfif packageKind EQ "shared">
            <cfreturn 20 />
        </cfif>

        <cfif packageKind EQ "core">
            <cfreturn 10 />
        </cfif>

        <cfreturn 0 />
    </cffunction>


    <cffunction name="_getPackagesFor" access="private" returntype="array" output="false">
        <cfargument name="capability" type="string" required="true" />

        <cfset var packages = [] />

        <cfloop array="#application.moopa_packages#" item="local.package">
            <cfif _packageLoads(local.package, arguments.capability)>
                <!--- App packages are mutually exclusive at runtime: APP_NAME chooses the active app. --->
                <cfif (local.package.kind ?: "") NEQ "app" OR (local.package.app_name ?: local.package.name) EQ application.app_name>
                    <cfset arrayAppend(packages, local.package) />
                </cfif>
            </cfif>
        </cfloop>

        <cfreturn packages />
    </cffunction>


    <cffunction name="_loadCfcDirectory" access="private" returntype="void" output="true">
        <cfargument name="target" type="struct" required="true" />
        <cfargument name="capability" type="string" required="true" />
        <cfargument name="label" type="string" required="true" />
        <cfargument name="skip" type="string" required="false" default="" />

        <cfloop array="#_getPackagesFor(arguments.capability)#" item="local.package">
            <cfset local.virtualDirectory = "#local.package.path#/#arguments.capability#" />
            <cfset local.physicalDirectory = expandPath(local.virtualDirectory) />

            <cfif NOT directoryExists(local.physicalDirectory)>
                <cfcontinue />
            </cfif>

            <cfdirectory action="list" directory="#local.physicalDirectory#" recurse="true" name="local.qComponents" filter="*.cfc" />
            <cfloop query="local.qComponents">
                <cfset local.componentName = listFirst(local.qComponents.name, ".") />
                <cfset local.relativeDirectory = replaceNoCase(local.qComponents.directory, local.physicalDirectory, "") />
                <cfset local.relativeDirectory = replace(local.relativeDirectory, "\", "/", "all") />
                <cfset local.componentPath = local.virtualDirectory & local.relativeDirectory & "/" & local.componentName />

                <cfif listFindNoCase(arguments.skip, local.componentName)>
                    <cfcontinue />
                </cfif>

                <cfif structKeyExists(arguments.target, local.componentName) AND arguments.capability NEQ "tables">
                    <cfthrow message="Duplicate #arguments.label# '#local.componentName#' loaded from #local.componentPath#. Package boundaries require unique component names." />
                </cfif>

                <cfset arguments.target[local.componentName] = CreateObject("component", local.componentPath).init() />
            </cfloop>
        </cfloop>
    </cffunction>


    <cffunction name="_setupLibs" access="private" returntype="void" output="true">

        <!--- lib.db first because later libs and services depend on the shared table metadata/runtime data API. --->
        <cfset application.lib["db"] = CreateObject("component", "/moopa/lib/db").init() />

        <cfset _loadCfcDirectory(application.lib, "lib", "library", "db") />

    </cffunction>



    <!---
        SCHEMA PREVIEW (?deploy=<DEPLOY_KEY>, Hub only). The SQL the Schema page lists, as plain text, for an operator
        without a sysadmin sign-in, such as just after a deploy that changed the table definitions. Moopa never runs it.
        The request that starts the application works it out as soon as the libraries are loaded, before anything reads
        a table the database may not have yet, and answers it once starting ends, or in place of the error page when
        starting fails. A running application answers it too. See docs/schema.md.
    --->
    <cffunction name="_schemaPreviewRequested" access="private" returntype="boolean" output="false" hint="Whether this request asks for the schema preview with the right key: ?deploy equal to DEPLOY_KEY, compared case-sensitively. Never true when DEPLOY_KEY is unset.">
        <cfset var key = server.system.environment.DEPLOY_KEY ?: "" />
        <cfset var given = url.deploy ?: "" />
        <cfreturn len(key) GT 0 AND isSimpleValue(given) AND compare(given, key) EQ 0 />
    </cffunction>


    <cffunction name="_schemaPreview" access="private" returntype="struct" output="false" hint="The schema preview's answer, { status, text }: compareDatabaseSchema's statements, each ended with a semicolon and a blank line, or NOTHING TO DEPLOY. Another app's is a 404, since only the Hub compares the schema.">
        <cfif (application.app_name ?: "") NEQ "hub">
            <cfreturn { "status": 404, "text": "The schema preview is only available from the Hub app." } />
        </cfif>

        <cfset var statements = application.lib.schemaSync.compareDatabaseSchema(application.lib.db.codeSchema) />
        <cfif NOT arrayLen(statements)>
            <cfreturn { "status": 200, "text": "NOTHING TO DEPLOY" } />
        </cfif>
        <cfset var text = "" />
        <cfloop array="#statements#" item="statement">
            <cfset text &= reReplace(trim(statement.statement), ";$", "") & ";" & chr(10) & chr(10) />
        </cfloop>
        <cfreturn { "status": 200, "text": text } />
    </cffunction>


    <cffunction name="_writeSchemaPreview" access="private" returntype="void" output="true" hint="Answers the request with a schema preview (_schemaPreview), in plain text, and ends it.">
        <cfargument name="preview" type="struct" required="true" />

        <cfheader statuscode="#arguments.preview.status#" />
        <cfheader name="Cache-Control" value="no-store" />
        <!--- One line, so no whitespace from here on joins the text --->
        <cfcontent type="text/plain; charset=utf-8" reset="true" /><cfoutput>#arguments.preview.text#</cfoutput><cfabort />
    </cffunction>



    <cffunction name="_setupControls" access="private" returntype="void" output="true">

        <cfset application.control = {} />
        <cfset _loadCfcDirectory(application.control, "controls", "control") />

    </cffunction>



    <cffunction name="_setupServices" access="private" returntype="void" output="true">

        <cfset application.service = {} />
        <cfset _loadCfcDirectory(application.service, "tables", "table service") />

    </cffunction>


    <cffunction name="_setupNavs" access="private" returntype="void" output="true">

        <cfset var navs = {} />
        <cfset var navSources = {} />
        <cfset var navPrecedence = {} />
        <cfset application.nav_overrides = [] />

        <cfloop array="#_getPackagesFor('navs')#" item="local.package">
            <cfset local.packagePrecedence = _packagePrecedence(local.package) />
            <cfset local.virtualDirectory = "#local.package.path#/navs" />
            <cfset local.physicalDirectory = expandPath(local.virtualDirectory) />

            <cfif NOT directoryExists(local.physicalDirectory)>
                <cfcontinue />
            </cfif>

            <cfdirectory action="list" directory="#local.physicalDirectory#" filter="*.json" name="local.qNavFiles" />
            <cfloop query="local.qNavFiles">
                <cfset local.fileName = listFirst(local.qNavFiles.name, ".") />
                <cfset local.filePath = "#local.physicalDirectory#/#local.qNavFiles.name#" />

                <cfif local.fileName EQ "sysadmin" AND (local.package.kind ?: "") NEQ "core">
                    <cfthrow type="moopa.systemRoutes.reserved" message="The sysadmin menu is Moopa's: delete #local.filePath# (a copy of, or link to, Moopa's System menu). Moopa shows sysadmins its own System menu below the app's; put project admin pages in a menu of the project's own. See moopa/docs/packages.md." />
                </cfif>

                <cffile action="read" file="#local.filePath#" variable="local.jsonContent" />

                <cfif NOT isJSON(local.jsonContent)>
                    <cfthrow message="Error parsing JSON file #local.qNavFiles.name#" />
                </cfif>

                <cfif structKeyExists(navs, local.fileName)>
                    <cfif local.packagePrecedence EQ navPrecedence[local.fileName]>
                        <cfset local.duplicateNav = {
                            nav: local.fileName,
                            new_file: local.filePath,
                            existing_file: navSources[local.fileName],
                            package: local.package.name,
                            package_kind: local.package.kind,
                            row: local.qNavFiles.currentRow,
                            record_count: local.qNavFiles.recordCount
                        } />
                        <cfset local.duplicateNavMessage = serializeJSON(local.duplicateNav) />
                        <cfthrow message="#local.duplicateNavMessage#" />
                    </cfif>

                    <cfif local.packagePrecedence LT navPrecedence[local.fileName]>
                        <cfcontinue />
                    </cfif>

                    <cfset arrayAppend(application.nav_overrides, {
                        nav: local.fileName,
                        selected_file: local.filePath,
                        overridden_file: navSources[local.fileName]
                    }) />
                </cfif>

                <cfset navs[local.fileName] = deserializeJSON(local.jsonContent) />
                <cfset navSources[local.fileName] = local.filePath />
                <cfset navPrecedence[local.fileName] = local.packagePrecedence />
            </cfloop>
        </cfloop>

        <cfset application.navs = navs />
        <cfset application.nav_id = createUUID() />

    </cffunction>









</cfcomponent>
