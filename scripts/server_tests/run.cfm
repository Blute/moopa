<!--- One server test file: Moopa's helpers, the project's own, then the file. Only a run that gets to the end says so. --->
<cfset variables.moopaTestFile = server.system.environment.MOOPA_TEST_FILE ?: "" />
<cfif (server.system.environment.MOOPA_TEST_SCHEMA ?: "") EQ "check">
    <cfset variables.moopaTestChanges = arrayLen(application.lib.schemaSync.compareDatabaseSchema(application.lib.db.codeSchema)) />
    <cfset systemOutput("MOOPA_TEST " & serializeJSON({ "event": "done", "changes": variables.moopaTestChanges }), true) />
<cfelseif NOT len(variables.moopaTestFile)>
    <cfset systemOutput('MOOPA_TEST {"event":"done"}', true) />
<cfelse>
    <cfinclude template="helpers.cfm" />
    <cfif fileExists("/var/www/tests/shared/server.cfm")>
        <cfinclude template="/tests/shared/server.cfm" />
    </cfif>
    <cfinclude template="/tests/#variables.moopaTestFile#" />
    <cfset systemOutput("MOOPA_TEST " & serializeJSON({ "event": "done", "checks": variables.moopaTest.checks }), true) />
</cfif>
