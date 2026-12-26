<cfcomponent key="0d0fd44c-6c5e-4a0e-a1fb-000000000012" open_to="logged_in">
    <cffunction name="get">
        <cfreturn '<!doctype html><title>Faulty</title><link rel="icon" href="data:,"><body>
            <div id="wide" style="width: 900px">Wide</div><img src="https://assets.invalid/a.png" alt="">
            <script>console.error("Sample console error"); fetch("/missing/"); setTimeout(() => { throw new Error("Sample page error"); });</script></body>' />
    </cffunction>
</cfcomponent>
