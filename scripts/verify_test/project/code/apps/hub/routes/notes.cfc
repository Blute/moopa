<cfcomponent key="0d0fd44c-6c5e-4a0e-a1fb-000000000011">
    <cffunction name="load">
        <cfquery name="local.notes" returntype="array">SELECT id::text AS id, title, body FROM note ORDER BY title</cfquery>
        <cfreturn { "records": local.notes } />
    </cffunction>

    <cffunction name="save">
        <cfif NOT len(trim(request.data.title ?: ""))>
            <cfheader statuscode="422" /><cfheader name="X-Refusal" value="true" />
            <cfreturn { "error": "Enter a title." } />
        </cfif>
        <cfreturn application.lib.db.save(table_name = "note", data = request.data, returnFormat = "cfml") />
    </cffunction>

    <cffunction name="remove">
        <cfquery>DELETE FROM note WHERE id = <cfqueryparam cfsqltype="other" value="#request.data.id#" /></cfquery>
        <cfreturn { "removed": true } />
    </cffunction>

    <cffunction name="echo">
        <cfreturn { "url": url, "data": request.data, "mark": request.mark ?: "none", "email": session.auth.profile.email ?: "nobody" } />
    </cffunction>

    <cffunction name="slow"><cfset sleep(500) /><cfreturn { "ok": true } /></cffunction>

    <cffunction name="fail">
        <cfthrow message="The sample failure" />
    </cffunction>
</cfcomponent>
