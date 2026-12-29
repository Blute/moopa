<cfif thisTag.executionMode EQ "start"><cfexit method="exitTemplate" /></cfif>
<cfset routes = application.lib.db.getService("moo_route") />
<cfset found = routes.parseRoute(attributes.route) />
<cfif structIsEmpty(found.stRoute) OR NOT structKeyExists(found.stRoute.endpoints, attributes.endpoint)>
    <cfheader statuscode="404" /><cfcontent type="text/plain" reset="true" />Not found<cfabort />
</cfif>
<cfif NOT (attributes.ignore_security ?: false) AND NOT routes.checkAccess(found, attributes.endpoint)>
    <cfif application.lib.auth.isLoggedIn()>
        <cfheader statuscode="403" /><cfcontent type="text/plain" reset="true" />Forbidden<cfabort />
    </cfif>
    <cflocation url="/login/" addtoken="false" />
</cfif>
<cfset target = createObject("component", found.stRoute.componentPath) />
<cfsavecontent variable="content"><cfset result = invoke(target, attributes.endpoint, found.params) /></cfsavecontent>
<cfset caller[attributes.returnContentVariable] = result ?: content />
<cfset thisTag.generatedContent = "" />
