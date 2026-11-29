<cfcomponent displayname="build" output="false" hint="The build: what this running app is made of. The project's commit (BUILD_COMMIT, with BUILD_REPO for its address, which the hosting passes), the Moopa commit (code/moopa-commit.txt, which the project's sync writes and its checks keep in step with code/moopa), the engine's version, and when this server started. docs/build.md.">

    <cffunction name="init" access="public" returntype="build" output="false">
        <!--- When the server started: kept in the server scope, so re-initialising an app doesn't move it, and every
              app this runtime serves reports the same time. --->
        <cflock scope="server" type="exclusive" timeout="10">
            <cfif NOT structKeyExists(server, "moopa_build_started_at")>
                <cfset server.moopa_build_started_at = dateTimeFormat(dateConvert("local2utc", now()), "yyyy-mm-dd'T'HH:nn:ss'Z'") />
            </cfif>
        </cflock>
        <cfreturn this />
    </cffunction>


    <cffunction name="current" access="public" returntype="struct" output="false" hint="The build, as System → App Summary shows it and /sysadmin/build/ answers it: { project: { repository, commit }, moopa: { commit }, engine, started_at, local }. A commit that isn't known is an empty string: the project's, before the hosting passes BUILD_COMMIT or on a local run; Moopa's, without code/moopa-commit.txt.">
        <cfset var environment = server.system.environment />
        <cfreturn {
            "project" = {
                "repository" = repository(environment.BUILD_REPO ?: ""),
                "commit" = commitOrEmpty(environment.BUILD_COMMIT ?: "")
            },
            "moopa" = { "commit" = moopaCommit() },
            "engine" = engineVersion(),
            "started_at" = server.moopa_build_started_at ?: "",
            "local" = (environment.APP_ENVIRONMENT ?: "production") EQ "development"
        } />
    </cffunction>


    <cffunction name="commitUrl" access="public" returntype="string" output="false" hint="A commit's address on GitHub, or an empty string when the repository or commit isn't known.">
        <cfargument name="repository" type="string" required="true" hint="owner/name" />
        <cfargument name="commit" type="string" required="true" />
        <cfif NOT len(arguments.repository) OR NOT len(arguments.commit)>
            <cfreturn "" />
        </cfif>
        <cfreturn "https://github.com/" & arguments.repository & "/commit/" & arguments.commit />
    </cffunction>


    <cffunction name="moopaCommit" access="private" returntype="string" output="false" hint="The commit code/moopa is at, from code/moopa-commit.txt beside it.">
        <cfset var path = reReplace(application.path.moopa, "[/\\]+$", "") />
        <cfset var file = reReplace(path, "[/\\][^/\\]+$", "") & "/moopa-commit.txt" />
        <cfif NOT fileExists(file)>
            <cfreturn "" />
        </cfif>
        <cfreturn commitOrEmpty(fileRead(file)) />
    </cffunction>


    <cffunction name="engineVersion" access="private" returntype="string" output="false" hint="RustCFML's own version. It reports itself as Lucee 7.<version> (server.lucee.version, e.g. 7.0.751.0 for v0.751.0), so Lucee-gated code runs; the part after 7. is RustCFML's.">
        <cfset var reported = server.lucee.version ?: "" />
        <cfif (server.lucee.versionName ?: "") NEQ "RustCFML" OR listLen(reported, ".") LT 2>
            <cfreturn "" />
        </cfif>
        <cfreturn listRest(reported, ".") />
    </cffunction>


    <cffunction name="commitOrEmpty" access="private" returntype="string" output="false" hint="A full or abbreviated git commit, lower case, or an empty string for anything else.">
        <cfargument name="value" type="string" required="true" />
        <cfset var commit = lCase(trim(arguments.value)) />
        <cfreturn reFind("^[0-9a-f]{7,40}$", commit) ? commit : "" />
    </cffunction>


    <cffunction name="repository" access="private" returntype="string" output="false" hint="A GitHub owner/name, or an empty string for anything else.">
        <cfargument name="value" type="string" required="true" />
        <cfset var name = trim(arguments.value) />
        <cfreturn reFind("^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$", name) ? name : "" />
    </cffunction>

</cfcomponent>
