<cfcomponent key="0d0fd44c-6c5e-4a0e-a1fb-000000000012" open_to="logged_in">
    <cffunction name="get">
        <cfreturn '<!doctype html><title>Faulty</title><link rel="icon" href="data:,">
            <link rel="stylesheet" href="/_moopa/static/moopa.css">
            <body><div class="moo-shell-root"><div class="moo-shell-main"><main class="moo-shell-content">
                <div id="wide" style="width: 900px">Wide</div>
                <div style="overflow-x: auto"><div id="held" style="width: 2000px">Scrolls by itself</div></div>
                <img src="https://assets.invalid/a.png" alt=""><img src="http://hub.localhost:59999/b.png" alt="">
            </main></div></div>
            <script>console.error("Sample console error"); fetch("/missing/"); setTimeout(() => { throw new Error("Sample page error"); });</script></body>' />
    </cffunction>
</cfcomponent>
