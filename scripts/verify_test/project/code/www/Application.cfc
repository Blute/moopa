<cfcomponent output="true" extends="moopa.application">
    <cfset this.moopa_app_urls = {
        "hub": server.system.environment.HUB_BASE_URL,
        "field": server.system.environment.FIELD_BASE_URL
    } />
    <cfset this.moopa_app_name = server.system.environment.APP_NAME />
    <cfloop collection="#this.moopa_app_urls#" item="app_key">
        <cfif (cgi.http_host ?: "") EQ reReplace(this.moopa_app_urls[app_key], "^https?://", "")>
            <cfset this.moopa_app_name = app_key />
        </cfif>
    </cfloop>
    <cfset this.name = "verify_sample_" & this.moopa_app_name />
    <cfset this.customTagPaths = [expandPath("/shared/tags"), expandPath("/moopa/tags")] />

    <cffunction name="onApplicationStart" access="public" returntype="boolean" output="true">
        <cfset super.onApplicationStart() />
        <cfset application.app_base_urls = duplicate(this.moopa_app_urls) />
        <cfreturn true />
    </cffunction>
</cfcomponent>
