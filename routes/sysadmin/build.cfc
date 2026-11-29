<!---
    /sysadmin/build/: the build, as JSON (application.lib.build, docs/build.md), for an agent or a script checking
    which commit, Moopa and engine an app is running, after a deploy say. It opens only to a request carrying the
    project's BEARER_TOKEN; a sysadmin sees the same on System → App Summary.
--->
<cfcomponent key="2d816237-21ea-45d9-88e5-cfafb6f2a3d9" open_to="bearer">

    <cffunction name="get" output="false" returntype="struct">
        <cfreturn application.lib.build.current() />
    </cffunction>

</cfcomponent>
