<cfcomponent>
    <cffunction name="init">
        <cfset this.definition = {
            "title": "Comment",
            "title_plural": "Comments",
            "fields": {
                "note_id": { "type": "uuid", "foreign_key_table": "note", "foreign_key_onDelete": "CASCADE" },
                "body": { "type": "text" }
            }
        } />
        <cfreturn this />
    </cffunction>
</cfcomponent>
