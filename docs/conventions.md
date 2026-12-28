# Conventions

Prefer convention over configuration. Start with the framework defaults for routine work.
Use judgement about workflows, business rules and material risks. A different interaction can
be appropriate without replacing the underlying components or relaxing safety rules.

How a Moopa project is built: its code, its files and its local runs. These belong to Moopa's layer of a project's
rules ([project-rules.md](project-rules.md)), at `code/moopa/docs/conventions.md` in every project, and change when
the project moves its Moopa submodule. A project departs from one only by an override at the top of its `AGENTS.md`
that names the convention and says why. Paths here are the project's.

**Before writing code, check if a Moopa skill covers it.** Skills are the authoritative reference for how work should
be done in a Moopa project. If a skill exists for the task, use it rather than improvising.

---

## Waking the database

Two settings in `code/www/.cfconfig.json` keep a hosted database asleep when nobody uses it, and let it wake cleanly
when someone does (Moopa's rules, "Keep the database asleep"):

- `"session": {"reapIntervalSecs": 0}` turns off RustCFML's session reaper. Left on, it removes expired sessions from
  the database every 60 seconds, and the database never sleeps. Don't remove it.
- The `project` datasource's `connectionTimeout` (30 seconds) covers a sleeping database waking: RustCFML drops a
  pool after 10 idle minutes, and at its 5-second default the first request after a quiet spell could fail with
  "failed to create PostgreSQL pool: timed out waiting for connection". Don't lower it.

`/healthz` deliberately doesn't query the database: point uptime monitors at it, not at the home page. Public pages,
the home page above all, should avoid querying the database for visitors who aren't signed in (Moopa's rules, "Keep
the database asleep"): bots request them around the clock, and a HEAD request runs the page's `get` just as a GET does.

---

## Running locally

- **To check an edit, use [`verify`](verification-cli.md)** where the operator permits a temporary database. It runs the
  working tree with synthetic data of its own and needs neither `make up` nor the dev database.
- **For ordinary shared development**, use `make up`. Follow the operator’s retention policy and use
  `make down` when finished with that stack. Never use a bare `docker compose up`: `make up` makes the HTTPS certificate the browser
  trusts first. Each app runs in its own container, and Caddy routes `https://<app>.localhost/` to it.
- **The project has no database of its own.** Its **dev database**, named by `PROJECT_DSN_*` in `.env`, is outside
  it. With an operator, `OPERATOR-RULES.md` ("Running a project locally") says where it is, how to make an empty one,
  and when it may be refreshed from production. `/setup/` runs only on an empty dev database.
- **A second local run beside another** (a git worktree, or another project using 443) sets its own
  `COMPOSE_PROJECT_NAME`, `MOOPA_HTTPS_PORT` and `MOOPA_HTTP_PORT` in its `.env`, never in `moopa.json`. Run
  `node code/moopa/scripts/worktree-env.mjs` in the worktree to bootstrap `.env` from the main checkout's dev `.env`
  (falling back to `.env.example`) with a unique `COMPOSE_PROJECT_NAME` and free host ports. Its apps are then
  `https://<app>.localhost:<MOOPA_HTTPS_PORT>/`. Worktrees share the project's dev database. Browsers don't separate
  cookies by port: if two local runs on the same hostname sign each other out, use a separate browser profile for one.
- **Every local run shares Docker's memory,** and when it runs out Docker kills a container (exit code 137). Run
  `make down` before deleting a worktree: afterwards nothing in it can stop its containers.
  `node code/moopa/scripts/local-stacks.mjs` lists the Compose projects running on the machine and marks those whose
  folder is gone; `--stop <project>` stops one of those, keeping its containers and volumes. A moved checkout looks the
  same as a deleted one, and the list covers every project on the machine, so an agent shows it to the user and asks
  before stopping any.

---

## Moopa-first Mindset

- **Use framework helpers** such as `db.save`, `db.search`, `db.read`, and `db.select` for standard CRUD.
- **Return JSON from PostgreSQL** where appropriate using `row_to_json`, `json_agg`, and related PostgreSQL JSON functions.
- **Use table definitions** for schema.
- **Write forms inline** with the components in Moopa's `moopa.js` (the `moopa-components` skill), not
  `<cf_control>` or `<cf_table_controls>`.
- **Use `req()`** for frontend-to-backend calls. A refusal is a 4xx answer marked `X-Refusal: true` with an
  `error`; a dialog that shows it passes `req({ …, handlesRefusals: true })` so `req()` doesn't also toast it
  (see the `moopa-routes` skill). Display `reqError(error)` as text in the dialog.
- **Use `<cfqueryparam>`** for every SQL parameter.
- **Use Moopa's classes and tokens** (Moopa's `docs/design.md`) for every page; the project's look is token overrides in `code/www/_static/theme.css`. No colour literals or utility classes in routes.
- **Use Font Awesome `<i>` elements** for icons (the `icons` skill) — not Iconify, Lucide, or legacy `<cf_icon>`.
- **Default app routes to secure access** unless deliberately opened.

---

## Package Layout

A project uses Moopa packages rather than the older `/project` layout.

Common package roots:

- `code/moopa/` — core framework package
- `code/apps/hub/` — hub app package
- `code/shared/` — project-wide tables, routes, tags, libraries
- `code/www/` — web root and top-level `Application.cfc`

Routes can be loaded from package route directories such as:

- `code/apps/hub/routes/`
- `code/moopa/routes/`
- `code/shared/routes/`

Table definitions can be loaded from package table directories such as:

- `code/shared/tables/`
- `code/apps/{app}/tables/`
- `code/moopa/tables/`

Custom tags are loaded from configured tag mappings such as:

- `code/apps/{APP_NAME}/tags/`
- `code/shared/tags/`
- `code/moopa/tags/`

---

## Key Local Skills

| Skill | When to use |
|-------|-------------|
| `moopa-browser` | Checking real controls, dialogs, saves and inline refusals |
| `moopa-routes` | Creating or modifying routes, endpoints, access control, frontend `req()` calls |
| `moopa-table-definitions` | Creating tables, adding fields, defining schema |
| `moopa-components` | Form fields, pickers, uploads and admin lists: inline markup bound to the components in `moopa.js` |
| `moopa-controls` | Maintaining legacy control tags |
| `moopa-react-islands` | Embedding or changing React islands |
| `moopa-queries` | Writing CFML/PostgreSQL queries, JSON aggregation, `db.select()` |
| `moopa-search` | Search endpoints, trigram search, JSONB search |
| `design-foundations` | UI layout, spacing, hierarchy, alerts, cards, and component composition |
| `alpine` | Alpine components, `$refs`, modals, scoping, interactive UI |
| `icons` | Font Awesome icons: markup, styles, navs |
| `assets-management` | File uploads, signed assets, R2/Cloudflare architecture |
| `sql-files` | SQL file naming and organisation in `config/sql/` |
| `route-map` | Adding, moving or deleting a route, or changing the links a page renders: keeps `route_links.json` in step |

For UI testing, follow the [verification guidance](#what-to-verify-and-what-to-keep) and any applicable browser skill.

---

## Skills

A skill is a local instruction set stored in a `SKILL.md` file.

### Available local skills

If discovery is unavailable, open `code/moopa/.agents/skills/<name>/SKILL.md` directly for a framework skill.
Use the project copy for a project-specific skill.

All skills under this directory are available to agents that support local skill discovery:

- `.agents/skills/*/SKILL.md`

Skill name resolution:

- Skill name = immediate folder name under `.agents/skills`.
- Examples:
  - `.agents/skills/alpine/SKILL.md` => `alpine`
  - `.agents/skills/moopa-components/SKILL.md` => `moopa-components`

### How to use skills

- If the user names a skill, use that skill for the turn.
- If the task clearly matches a skill's description, use that skill even if not explicitly named.
- Use the minimal set of skills needed.
- Read the skill's `SKILL.md` before implementing.
- Resolve relative paths referenced by a skill relative to that skill's folder.
- Load extra references only as needed; do not bulk-load unrelated files.
- If a named skill is missing or unreadable, say so briefly and proceed with the best fallback.

---

## Where logic goes

Ask what needs the code. [Why logic stays in the endpoint](decisions/logic-stays-in-the-endpoint.md) gives the reasons.

| Needed by | Goes in |
|---|---|
| One endpoint | That endpoint |
| Several endpoints of one route | A private function in the route's file |
| Another route, another app or a job | A project library: `code/shared/lib`, or the app's own `lib` when only that app needs it |
| Every project | Moopa |
| Only a test | The test |

- An endpoint checks what was sent, applies the rules, saves with `application.lib.db`, and answers. It turns
  a request down with `application.lib.core.refuse()`.
- Move code to a library when something outside the route needs it, and not before in case something might.
- Leave existing code in its library when moving it would mean copying real logic, or making the library's private
  functions public. Say so in the route's `hint`, naming the library.
- Never make a library function, or make a private one public, only so that a test can call it.

## Shared validation

- Before writing a check, look for one in the project's libraries. Once more than one route, app or job applies a rule, it lives in
  the library that owns the concept. Use the same normalisation for lookups and writes, including imports and
  direct SQL callers.
- When several workflows accept the same value, share a small CFML function that parses it without
  writing, querying or reading session state. Return the cleaned value or a validation problem. A form
  can refuse the first problem in its usual way, while an import can collect problems with row numbers.
- Each operation chooses which fields it may write and handles missing keys, blanks, nulls and zero
  deliberately. For example, a blank can clear a value on edit but leave it unchanged during an import.
  Never pass an entire submitted struct to `db.save()` just because its values passed validation.
- Keep permissions, related-record checks and transaction boundaries in the operation. Reuse existing
  field metadata for shared choices. A database constraint can protect a fact that must hold for every
  writer, but adding a CFML rule alone requires no schema change.

## Forms

A page writes its form in its own route: the markup inline, with Moopa's classes, and the behaviour from the
components in Moopa's `moopa.js` (`numberInput`, `dateQuick`, `comboSingle`, `fileUpload`, `adminList` and the rest).
Read the `moopa-components` skill before building or changing a form, and see each component working, with markup
to copy, at System → Components (`/sysadmin/components`).

- `moopa.js` also brings `req()`, toasts and the filter helpers; `moopa_layout` loads it.
- A component Moopa lacks, or an option one lacks, is added to `moopa.js` in a Moopa pull request, never copied into
  the project.
- Give filters/forms sensible max widths; do not let simple inputs sprawl across the full viewport.
- Use toasts (`window.toast`, from `moopa.js`) for transient success/error feedback instead of permanent inline success alerts.

`<cf_control>`, `<cf_table_controls>` and their control templates are Moopa's legacy forms, kept for older projects
(the `moopa-controls` skill). Don't start a form with them.

---

## Design

Read `DESIGN.md` and Moopa's `docs/design.md` before UI work.

- Pages render in `<cf_layout_default>` (`code/apps/{app}/tags/layout_default.cfm`), a thin wrapper around Moopa's `moopa_layout`.
- Markup uses Moopa's primitives: `page`, `page-header`, `card`, `btn`, `field`, `table`, `stack`, `cluster`…
- The project's look is `code/www/_static/theme.css`: token overrides only. Check it at System → Theme.
- There is no CSS build. Styles a screen needs and Moopa lacks go in a `<style>` block on that page using tokens; a component a second project could use belongs in Moopa.

Core composition rule: never put cards inside cards unless genuinely unavoidable. Use alerts, sections, dividers, list rows, or subtle panels inside a card instead.

---

## Route Patterns

- Route CFC file path determines the URL within its package mount.
- Every route CFC needs a unique `key` UUID.
- Generate UUIDs with `uuidgen`.
- Logic lives in the endpoint: see [where logic goes](#where-logic-goes).
- Page endpoints (`get`) output HTML.
- Data endpoints (`load`, `save`, `search`, `delete`, etc.) return JSON-compatible data.
- After adding/renaming route functions, re-init the app.
- Each package lists its routes, and the pages each links to, in `route_links.json` beside `routes/` (System → Route Access draws its map from it). Update it with the `route-map` skill whenever a route or its links change; `moopa-checks` fails when it is out of step.
- Use route/package metadata for access control; do not leave sensitive routes open by accident.

## System Filter Layouts

- Use the `moopa-routes` skill's filter layout standards for hub/system pages.
- Top filter cards are the default for simple table/list pages with one to three filters.
- Left filter sidebars are only for complex/exploratory pages with grouped filters, counts, summaries, or more than three controls.
- Do not invent ad-hoc filter bars inside data card headers; filters belong in a standard top card or standard left sidebar.
- Page actions such as New, Re-init, or destructive actions belong in the page header, not in filter cards.

---

## Table Definitions

- Use `int4` for integers, not `int`.
- Use `timestamptz` for timestamps, not plain `timestamp`.
- `id`, `created_at`, and `last_updated_at` are framework-managed.
- Many-to-many fields should normally be saved through `application.lib.db.save()` on the parent record with the relationship field populated as an array of foreign IDs.
- Avoid manually inserting into bridge tables unless there is a specific, justified migration/repair reason.

---

## Read-modify-save

When reading a record to modify and save back:

- Use `sql_type="simple"` and `returnFormat="cfml"` where appropriate.
- Avoid saving condensed FK structs back into scalar FK fields.
- JSONB columns are handled by `db.save()`; do not pre-`serializeJSON()` ordinary values unless the API explicitly requires it.

---

## Database and Schema

The project's dev database is outside it (Running locally, above).

- Prefer Moopa schema tooling and table definitions for schema changes.
- Use System → Schema (`/sysadmin/schema/`) to compare code definitions with the live database and generate SQL.
- Moopa's `lib/schemaSync.cfc` marks every statement it returns `destructive`: true only for dropping a column the definitions no longer declare. System → Schema hides those until **Show destructive** is on, and refuses to render a statement without the flag (`code/moopa/docs/schema.md`).
- Keep SQL files in `config/sql/` following the `sql-files` skill when scripts are needed.
- Direct database inspection should be careful and read-only unless the user explicitly asks for a data/schema change.

---

## Verification & Browser/UI Validation

### What to verify and what to keep

Use the requirement to name the actor, expected outcome and what must stay unchanged. Choose the simplest check that can
observe each material risk. Run relevant existing checks. For a UI change, start with the actual
interaction when authorised. One journey can cover several rows. Skip unrelated rows.

| Change | How to check |
|---|---|
| Startup, scripts or routes | Check the affected app starts, schema preview and engine logs. Use `node --check` on edited JS and `python3 code/moopa/scripts/assert-route-links.py` for route links. |
| Controls and refusals | Use [moopa-browser](../.agents/skills/moopa-browser/SKILL.md). Click the visible control, use the dialog and check the result. |
| CRUD, workflow or business rule | Call the narrowest real endpoint or use the changed screen. Check the same record and significant side effects against an independently known result. |
| Access or sign-in | Use separate authenticated actors on the same record. Check lists and direct access where relevant. A refused write must leave protected data unchanged. |
| SQL and schema | Use disposable PostgreSQL. Check a representative old row or conflicting write when relevant. |
| Import, export or report | Inspect the actual file or rows for expected identities, totals and exclusions. |
| Stale edits or races | Only when at risk, use independent sessions. Isolate the intended refusal reason and check which write persisted. Coordinate simultaneous requests when ordering matters. |
| Failure, offline or retry | When the change affects recovery, reproduce the interruption. Check visible status, what stays intact and how the user recovers. Observe the retry while pending and after it settles. |
| Layout or device | Check the affected viewport and scrolling area. Use a physical device for hardware claims. |

From the project root, use the [verification CLI](verification-cli.md) where the operator permits
isolated verification. Substitute the project's fixture actor, path and data. Match the real caller.
A body selects POST, including an empty JSON object. Without a body, the method is GET.

```sh
./code/moopa/scripts/verify up
./code/moopa/scripts/verify try /orders/ load --as buyer
./code/moopa/scripts/verify try /orders/ save --as buyer --data '{"reference":"A-1"}'
./code/moopa/scripts/verify sql "SELECT count(*) FROM orders WHERE reference = 'A-1'"
```

Use `reset` between independent scenarios when you can discard the current changes to the disposable
database. For a committed snapshot in production mode, see [disposable Hub verification](disposable.md).

For a shared change, look for other readers and writers, including imports and reports. Check an adjacent
path when it shares a plausible failure. For public routes check that changes preserve database sleep.
If a header matters, inspect the real response. A 409 alone cannot prove `X-Refusal: true`.
The committed snapshot helper's `Session.request()` and `Session.endpoint()` return status and body only.
Write a script only where it helps, for example to coordinate a race or repeat a complex setup.

Stop when the normal path and identified risks have credible evidence. Avoid repeating the same proof at
several layers. Investigate unexpected results and report any blocked checks. A blocked check cannot pass.

**Default to no new permanent test.** Being an endpoint isn't a reason for one, and neither is having been moved. Decide in this order:

1. If the database can stop the mistake, with a foreign key or a unique index, let it. That needs no permanent test. Before
   adding one to a live project, check that its data doesn't already break the rule.
2. Otherwise keep a test when a mistake would do real harm and nobody would notice quickly: data is lost, someone sees
   what they shouldn't, or a number people rely on is wrong.
3. Also keep one for something that has broken before, or logic that is easy to get wrong: limits, dates, money, or two
   people acting at once.
4. Check everything else while building, and don't keep the check.

A test calls the endpoint, as the page does. Who may use the endpoint is a separate test, kept only where a mistake would
matter. Each must express the lasting rule through observable behaviour. Prefer extending an existing case. Check a framework guarantee once in Moopa and keep project-specific rules in the
project. Avoid assertions about source text, private calls or behaviour already guaranteed by another check.
Add one as a single file for [`code/moopa/scripts/test`](testing.md), which supplies the runner, database and helpers.
Never write a runner in a project.

Prove a kept test can fail for the intended reason, using the original bug or a temporary local change that
breaks the rule. Restore the working version and rerun it. Keep useful synthetic examples such as a corrected
reading or an unusually tall image when they can serve several checks. Discard one-off scripts. When a valid
refactor breaks a test, check the rule before changing the assertion. Consolidate duplicates while preserving
distinct risks. A test that rarely fails can still protect an important boundary.

Report what you checked, any failures and what remains unverified.

**Justify each new permanent test in the pull request**, under the heading **New permanent tests**. Give each new
check one line: the mistake it guards against, and how it was shown to fail when the rule was broken. Write "None"
when there are none. A check without that line comes out. Checks that only moved don't need one.

Apply the following checks as appropriate.

### 1. Static & CFML runtime checks (always, as applicable)

- Run `node --check` on modified JavaScript files.
- If routes or page links changed, run the `route-map` check so `route_links.json` stays in step.
- When verifying running `.cfc`, `.cfm`, or SQL changes, exercise each affected entry point in the browser
  or with `verify try`. A browser save counts. Only repeat it if there is a separate risk the browser
  cannot establish. Check expected refusals against the specific action and resulting state.
  Without a permitted temporary database, follow the operator's policy for authorised dev checks:
  1. Ensure the local dev database is running (`OPERATOR-RULES.md`, "Running a project locally").
  2. In a worktree without `.env`, run `node code/moopa/scripts/worktree-env.mjs` first.
  3. Start the stack with `make up`.
  4. Hit every modified route (for example with `curl -k`; for authenticated routes under
     `APP_ENVIRONMENT=development`, use the dev sign-in link shown on the sign-in page).
  5. Check `make logs` and confirm zero RustCFML compile or runtime errors.
  6. Follow the operator’s retention policy for that stack.

### 2. Browser/UI validation (UI changes when requested or under autonomous verification)

When a change touches UI and browser verification is requested (or authorized by an autonomous workflow):

- Render the affected route with an authorised browser tool. For a requested live review in T3 Code,
  use the native `preview_*` tools. Close tabs you opened
  unless the user wants them kept open or is using them.
- For authorised automated UI checks on configured projects, use the [browser skill](../.agents/skills/moopa-browser/SKILL.md).
  Start the working tree with `verify up`, then `verify look <path> --as <actor>`. Exercise the visible
  control in that session and wait for an observable result with a timeout. Report a timeout as inconclusive.
  If the stack or actor is unavailable, report the gap. A reconstructed page or mocked response can
  check an isolated case but cannot verify the application interaction or layout.
- Check browser console errors and page errors. [`verify look <path> --as <actor>`](verification-cli.md#pages-in-a-browser)
  prints both, with failed requests and sideways scrolling, for a page on a verification stack.
- Validate Alpine interactions, not just static HTML.
- Inspect the affected area at relevant widths. Compare before and after for changes to alignment or movement. Use `verify look --current --as <actor>` to capture an interaction without restarting the browser. Report blocked visual assets separately.
