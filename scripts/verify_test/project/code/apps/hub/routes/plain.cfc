<cfcomponent key="0d0fd44c-6c5e-4a0e-a1fb-000000000013" open_to="logged_in">
    <cffunction name="get">
        <cfreturn '<!doctype html><title>#session.auth.profile.email#</title><link rel="icon" href="data:,"><body>Plain</body>' />
    </cffunction>
</cfcomponent>
