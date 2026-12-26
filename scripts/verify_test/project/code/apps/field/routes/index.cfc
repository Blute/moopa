<cfcomponent key="0d0fd44c-6c5e-4a0e-a1fb-000000000020" open_to="logged_in">
    <cffunction name="get">
        <cfreturn { "app": application.app_name, "email": session.auth.profile.email } />
    </cffunction>
</cfcomponent>
