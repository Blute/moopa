<cfcomponent>
    <cffunction name="init"><cfreturn this /></cffunction>
    <cffunction name="isLoggedIn" returntype="boolean" output="false">
        <cfreturn structKeyExists(session, "auth") AND structKeyExists(session.auth, "profile") />
    </cffunction>
    <cffunction name="getCurrentProfile" returntype="struct" output="false">
        <cfreturn isLoggedIn() ? session.auth.profile : {} />
    </cffunction>
    <cffunction name="isSysAdmin" returntype="boolean" output="false">
        <cfreturn session.auth.is_sysadmin ?: false />
    </cffunction>
    <cffunction name="isValidated" returntype="boolean" output="false"><cfreturn false /></cffunction>
</cfcomponent>
