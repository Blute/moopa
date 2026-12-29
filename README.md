# moopa

Agents: read [AGENTS.md](AGENTS.md) first.

- [Packages](docs/packages.md): how one codebase runs several apps, where code belongs, and why Hub's System pages (`/sysadmin`) are Moopa's alone.
- [Routing](docs/routing.md): how a request reaches a route through the engine's fallback and the home page, why a visitor's `?route=` doesn't choose the route, and the one entry (`/_moopa.cfm` requested directly) that rules in front of the app should refuse.
- [Route access](docs/route-access.md): who opens a route at each `open_to` level, the order the checks run, and `this.moopa_validated_without_login` (with its session check, `this.moopa_validated_session_check`) for projects that validate visitors without a login.
- [Route links](docs/route-links.md): `route_links.json`, the record of which pages each route links to, read by System → Route Access.
- [Object storage](docs/object-storage.md): S3 and Cloudflare R2 through Moopa's own client, and uploads from the browser checked at both ends (`file_upload`, and `video_upload` for Cloudflare Stream videos), and published files: a stored file answered at a fixed, readable address on the project's own site without a signature, declared on a file field (`publish`) or published by hand (`published_files`), opt-in. **Apps upgrading from a Moopa that used the Lucee S3 extension must add `this.s3.defaultLocation`**; see its "Upgrading an existing app". **Apps upgrading to checked uploads must sync the schema, move their upload endpoints to `file_upload` and redeploy the assets Worker**; see "Upgrading to checked uploads". **Apps upgrading to checked video uploads must sync the schema and start and finish videos through `video_upload`**; see "Upgrading to checked video uploads".
- [Schema](docs/schema.md): System → Schema, the statements Moopa's `schemaSync` library proposes, how it compares expressions, and destructive statements hidden by default. **Apps upgrading must delete their own `code/apps/hub/lib/schemaSync.cfc`**; see its "Upgrading an existing app".
- [Local mode](docs/local-mode.md): Moopa runs in modern local mode, where a variable a function assigns without a scope belongs to that call, and refuses to start in any other. **Apps upgrading must check their own functions for a variable one sets and another reads**; see its "Upgrading".
- [Re-initialising](docs/reinitialising.md): `?init`, who may restart an app (development, a sysadmin through `req()`, or an operator with `PROJECT_INIT_KEY`), and how.
- [Checking changes](docs/verification-cli.md) with `scripts/verify`: the working tree on a disposable stack of its own, requests as named people, and the rows each one changed.
- [Permanent tests](docs/testing.md) with `scripts/test`: one feature, what a branch affects, or everything, with a new database for each file.
- [End to end tests](docs/end-to-end-tests.md): plain steps a fresh agent follows in a real browser, when the user agrees.
- [Disposable Hub verification](docs/disposable.md) runs synthetic scenarios in an isolated local database.
- [Conventions](docs/conventions.md): how a Moopa project is built (routes, forms, tables, queries, design, the skills to use, running it locally), part of Moopa's layer of a project's rules. A project's `AGENTS.md` loads them and holds only its own rules and overrides.
- [Decisions](docs/decisions/): why Moopa is the way it is, starting with [why logic stays in the endpoint](docs/decisions/logic-stays-in-the-endpoint.md).
- [Project rules](docs/project-rules.md): how every Moopa project is worked on: the three layers of rules (Moopa's, the operator's, the project's), overrides, the floor rules no layer may override, and the rules for production, the database, secrets and git.
- [Build](docs/build.md): what a running app is made of (the project's commit, the Moopa commit, the engine and when it started), shown on System → App Summary and answered as JSON at `/sysadmin/build/` to the project's bearer token. **Apps upgrading must sync and add `scripts/assert-moopa-commit.py` to their checks**; see its "Keeping the Moopa commit in step".
- [Agent skills](docs/agent-skills.md): Moopa's skills for agents, and linking them into a project with `scripts/link-skills.sh`.
- [Email](docs/email.md): transactional email through Cloudflare Email Sending (`application.lib.email`), and how framework email falls back to a project's Postmark library.
- [Sign-in](docs/signin.md): passwordless sign-in by emailed link, Continue with Google, invitations and sign-in activity.
- [Impersonation](docs/impersonation.md): links that sign a browser in as someone else, made on System → Impersonation and opened through the project's `/auth/impersonate/` route. **Apps upgrading must hand that route to `application.lib.impersonation` and delete their own `lib/impersonate.cfc`**; see its "Upgrading an existing app".
- [Account pages](docs/account.md): the profile pages Moopa serves, and replacing one in a project.
- [Errors](docs/errors.md): what Moopa does with an uncaught error, who sees its details (`this.moopa_error_details`), and replacing the error page.
- [Search](docs/search.md): `db.search()`'s arguments, `sql_type` for linked records, and the order of text-search results (score, then primary key).
- [Design](docs/design.md): Moopa's own vanilla-CSS design for the System pages, the `moopa_layout` tag a project page can opt in to, theming by tokens, and serving the static files under content-hash names (`this.moopa_anonymous_static_path`).
