<cfcomponent output="false" extends="/var/www/code/moopa/application"
             hint="Starts Hub's libs and services for one server test file, on the database scripts/test made for it. See docs/testing.md.">

    <!--- The command line reads no .cfconfig.json, where a served app has these. --->
    <cfset this.name = "moopa_server_test" />
    <cfset this.moopa_app_name = "hub" />
    <cfset this.sessionManagement = true />
    <cfset this.mappings = { "/moopa": "/var/www/code/moopa", "/apps": "/var/www/code/apps", "/shared": "/var/www/code/shared", "/tests": "/var/www/tests" } />
    <cfset this.customTagPaths = ["/var/www/code/apps/hub/tags", "/var/www/code/shared/tags", "/var/www/code/moopa/tags"] />
    <cfset this.datasources["project"] = {
        "driver": "postgresql",
        "host": server.system.environment.PROJECT_DSN_HOST,
        "port": server.system.environment.PROJECT_DSN_PORT,
        "database": server.system.environment.PROJECT_DSN_DATABASE,
        "username": server.system.environment.PROJECT_DSN_USERNAME,
        "password": server.system.environment.PROJECT_DSN_PASSWORD
    } />

    <cffunction name="OnApplicationStart" access="public" returntype="boolean" output="true">
        <!--- scripts/test turns this setting on in the server it starts, so no other database is ever written to. --->
        <cfquery name="local.q" returntype="array">SELECT COALESCE(current_setting('moopa.disposable', true), '') AS disposable</cfquery>
        <cfif local.q[1].disposable NEQ "on">
            <cfthrow message="Server tests run only in the database scripts/test makes for them." />
        </cfif>
        <cfset application.app_name = "hub" />
        <cfset application.base_url = server.system.environment.BASE_URL />
        <cfset application.system_routes = true />
        <cfset application.moopa_packages = _getMoopaPackages() />
        <cfset application.path = {} />
        <cfloop array="#application.moopa_packages#" item="local.package">
            <cfset application.path[local.package.name] = expandPath(local.package.path) />
        </cfloop>
        <cfset application.lib = {} />
        <cfset _setupLibs() />
        <cfif (server.system.environment.MOOPA_TEST_SCHEMA ?: "") EQ "apply">
            <cfloop array="#application.lib.schemaSync.compareDatabaseSchema(application.lib.db.codeSchema)#" item="local.change">
                <cfquery>#preserveSingleQuotes(local.change.statement)#</cfquery>
            </cfloop>
        </cfif>
        <cfset application.moopa_static = createObject("component", "/moopa/internal/static/static_files").init(root = expandPath("/moopa/static"), anonymous_path = "", development = false) />
        <cfset _setupControls() />
        <cfset _setupServices() />
        <cfreturn true />
    </cffunction>

    <cffunction name="OnRequestStart" access="public" returntype="boolean" output="true">
        <cfargument name="TargetPage" type="string" required="true" />
        <cfreturn true />
    </cffunction>

    <!--- As a tag the page has a scope of its own, so a file's plain variables are seen by its functions. Included here
          they would be this function's locals, which no function it declares can see. --->
    <cffunction name="OnRequest" access="public" returntype="void" output="true">
        <cfargument name="TargetPage" type="string" required="true" />
        <cfmodule template="run.cfm" />
    </cffunction>

    <cffunction name="OnRequestEnd" access="public" returntype="void" output="true"></cffunction>

    <cffunction name="OnError" access="public" returntype="void" output="true" hint="The command line shows nothing of an uncaught error.">
        <cfargument name="Exception" type="any" required="true" />
        <cfargument name="EventName" type="string" required="false" default="" />
        <cfset var at = (arguments.Exception.tagContext ?: []).map(function(frame) { return arguments.frame.template & ":" & arguments.frame.line; }) />
        <cfset systemOutput("MOOPA_TEST " & serializeJSON({ "event": "crash", "message": arguments.Exception.message & " " & (arguments.Exception.detail ?: ""), "at": at }), true) />
    </cffunction>

</cfcomponent>
