<cfcomponent>
    <cffunction name="init">
        <cfset this.definition = {
            "title": "Note",
            "title_plural": "Notes",
            "fields": {
                "title": { "type": "varchar", "nullable": false },
                "body": { "type": "text" }
            }
        } />
        <cfreturn this />
    </cffunction>
</cfcomponent>
