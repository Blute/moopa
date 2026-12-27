<cfcomponent key="0d0fd44c-6c5e-4a0e-a1fb-000000000013" open_to="logged_in">
    <cffunction name="get">
        <cfreturn '<!doctype html><title>#session.auth.profile.email#</title><link rel="icon" href="data:,">
            <link rel="stylesheet" href="/_moopa/static/moopa.css">
            <body><div class="moo-shell-root"><div class="moo-shell-main"><main class="moo-shell-content">
                <div style="overflow-x: auto"><div style="width: 2000px">Scrolls by itself</div></div>
                <div style="min-height: 1100px"></div>
                <button onclick="document.querySelector(&quot;dialog&quot;).showModal()">Edit</button>
                <dialog><input aria-label="Reference"></dialog>
            </main></div></div></body>' />
    </cffunction>
</cfcomponent>
