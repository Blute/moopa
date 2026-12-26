---
name: moopa-routes
description: Create Moopa route CFCs with endpoints and frontend API calls. Use when creating new routes, adding endpoints (load, save, search, delete), calling backend with req(), or understanding how body{} maps to request.data.
---

# Moopa Routes - Endpoints and API Patterns

## Core Concept: File-Based Routing

Routes are CFC files in `code/apps/{app}/routes/` that map directly to URLs:

| File Path | URL |
|-----------|-----|
| `routes/index.cfc` | `/` |
| `routes/admin/users.cfc` | `/admin/users/` |
| `routes/admin/products.cfc` | `/admin/products/` |
| `routes/admin/[customer_id]/profile.cfc` | `/admin/{customer_id}/profile/` |

**URL slug convention:** filenames and directory names map verbatim — underscores stay underscores, they are **not** converted to hyphens. Pick filenames that read well as URL slugs (e.g. `coming_soon.cfc` → `/hub/coming_soon/`).

Dynamic slugs like `[customer_id]` become `arguments.customer_id` in endpoint functions.

## Route CFC Structure

```cfml
<cfcomponent key="a1b2c3d4-e5f6-7890-abcd-ef1234567890" open_to="security">

    <!--- Data endpoint: returns JSON --->
    <cffunction name="load">
        <cfreturn application.lib.db.read(table_name="my_table", id=arguments.id) />
    </cffunction>

    <!--- Save endpoint: returns JSON --->
    <cffunction name="save">
        <cfreturn application.lib.db.save(table_name="my_table", data=request.data) />
    </cffunction>

    <!--- Render HTML page (default endpoint, no return statement) --->
    <cffunction name="get">
        <cf_layout_default>
            <div x-data="my_component">
                <!-- HTML with Alpine.js -->
            </div>
        </cf_layout_default>
    </cffunction>

</cfcomponent>
```

**Important:** Always start with `open_to="security"` (sysadmin only) for new routes. This ensures the route is locked down by default until you explicitly grant broader access.

### Component Attributes

| Attribute | Values | Purpose |
|-----------|--------|---------|
| `key` | UUID | **Required.** Unique identifier — generate via `uuidgen`, never hand-crafted. Keys must be globally unique across the entire codebase. Missing or empty key throws `No Key Defined for <route>` from `moo_route.cfc` on first request — this is the framework-side check that route identity is wired up before any authorisation logic runs. |
| `open_to` | `public`, `bearer`, `logged_in`, `validated`, `security` | Access control (see below) |
| `auth_type` | app auth realm, e.g. `hub`, `www`, `shop`, ... | Restricts which auth source's profiles can hit this route. Normally inherited from the active app package. Declare it on a route only for unusual cross-realm cases. |

### Access Control: open_to Options

| Value | Description | Use Case |
|-------|-------------|----------|
| `security` | Requires security/admin role | **Default for new routes** - Admin panels, system settings |
| `logged_in` | Requires authenticated user | User dashboards, app pages after access granted |
| `validated` | Logged in, and the project's `application.lib.auth.isValidated()` is true | Pages for people the project has verified (a customer, a confirmed email) |
| `bearer` | Requires Bearer token in Authorization header | External API integrations, webhooks |
| `public` | No authentication required | Landing pages, login, public APIs |

**Best Practice:** Always use `open_to="security"` for new routes unless otherwise specified. This locks the route to sysadmin only until you explicitly grant broader access.

- Unauthenticated users accessing `logged_in` or `security` routes are redirected to login
- `bearer` validates against `BEARER_TOKEN` environment variable
- Default is `security` if omitted
- A project that validates visitors without logging them in can open `validated` routes to them with `this.moopa_validated_without_login = true` in its `Application.cfc` (default `false`). It grants only `validated` routes, only to a session with a profile in this app; never `logged_in`, `security` or `bearer`. Such a session is re-checked once a minute: by its stay-signed-in device if it has one, else by the project's `this.moopa_validated_session_check = "<lib>.<method>"`, called as `application.lib.<lib>.<method>(auth = session.auth)` and returning `false` once what backs the validation is revoked or expired (Moopa then ends `session.auth`). With neither, the project owns the session's lifetime. Read `code/moopa/docs/route-access.md` before turning it on.

The full levels, the order the checks run and the setting: `code/moopa/docs/route-access.md`.

```cfml
<!--- New route - start with security (sysadmin only) --->
<cfcomponent key="..." open_to="security">

<!--- After access granted - logged-in users --->
<cfcomponent key="..." open_to="logged_in">

<!--- API route - requires Bearer token --->
<cfcomponent key="..." open_to="bearer">

<!--- Public route - anyone can access --->
<cfcomponent key="..." open_to="public">
```

For `bearer` routes, clients must include the Authorization header:
```
Authorization: Bearer <token>
```

### App-level auth type

In package-based Moopa apps, the active app package normally defines the default `auth_type`. Most route CFCs should omit `auth_type` and inherit the app realm.

Use route-level `auth_type` only when a route intentionally belongs to a different identity realm than its app package. The framework rejects requests where `session.auth.profile.auth_type` does not match the effective route `auth_type`.

## Return Behavior

Moopa automatically handles return values:

| Scenario | Result |
|----------|--------|
| No `<cfreturn>` | Generated output returned as HTML |
| Return struct or array | Automatically serialized to JSON |
| Return query | Automatically serialized to JSON |
| Return string (already JSON) | Returned as-is |

**Important:** Route endpoints should not declare `output="true"`. Leave `output` unset on route `cffunction`s, including `get` endpoints that render HTML. Moopa handles endpoint output/returns without needing `output="true"`, and adding it is considered an anti-pattern in this codebase.

**Best practice:** Have queries return JSON directly from PostgreSQL (see `moopa-queries` skill). This avoids double-serialization:

```cfml
<!--- GOOD: Query returns JSON string, returned as-is --->
<cffunction name="load">
    <cfquery name="qData">
    SELECT COALESCE(row_to_json(data)::text, '{}') as recordset
    FROM (SELECT * FROM my_table WHERE id = <cfqueryparam cfsqltype="other" value="#arguments.id#" />) AS data
    </cfquery>
    <cfreturn qData.recordset />
</cffunction>

<!--- AVOID: Returns query object, Moopa must serialize --->
<cffunction name="load">
    <cfquery name="qData">SELECT * FROM my_table</cfquery>
    <cfreturn qData />
</cffunction>
```

## Escaping Hash Signs

In CFML, `#` is used for variable interpolation. Use `##` to output a literal `#` character:

| Context | Syntax | Output |
|---------|--------|--------|
| Variable | `#name#` | Value of `name` |
| Literal hash | `##` | `#` |
| CSS color | `color: ##ff0000;` | `color: #ff0000;` |
| HTML anchor | `href="##section"` | `href="#section"` |

```cfml
<!--- Variable interpolation --->
<cfset var name = "John" />
<p>Hello, #name#</p>    <!--- Outputs: Hello, John --->

<!--- Literal hashes in output --->
<div style="color: ##ff0000;">Red text</div>
<a href="##section">Jump to section</a>
```

## HTTP Method → Function Name Routing

Moopa routes HTTP methods directly to CFC functions with matching names. A `GET` request calls `get()`, a `POST` request calls `post()`, etc. The `req()` helper on the frontend uses the `x-endpoint` URL parameter to override this default, allowing named endpoints like `load`, `save`, `search`.

| HTTP Method | Function Called | How It's Triggered |
|-------------|---------------|-------------------|
| `GET` (no endpoint) | `get()` | Browser navigation, direct URL |
| `HEAD` (no endpoint) | `get()` | Link checkers, uptime monitors, crawlers. The engine sends `get()`'s status and headers without the body |
| `POST` (no endpoint) | `post()` | Direct POST (e.g. webhooks, external services) |
| via `req({endpoint: 'load'})` | `load()` | Frontend `req()` adds `?x-endpoint=load` |
| via `req({endpoint: 'save', body: ...})` | `save()` | Frontend `req()` adds `?x-endpoint=save` |

**Key implication:** For webhooks and external callbacks that POST directly (without `x-endpoint`), the function **must** be named `post`, not a custom name like `webhook`:

```cfml
<!--- Webhook route: external service POSTs directly --->
<cfcomponent key="..." open_to="public">
    <cffunction name="post">
        <!--- Handle inbound POST from external service --->
    </cffunction>
</cfcomponent>
```

### Named Endpoints (via req)

For frontend-driven routes, use descriptive function names. The `req()` function passes the endpoint name via `x-endpoint`:

| Endpoint Name | Purpose | Triggered By |
|---------------|---------|-------------|
| `get` | Render HTML page | Browser GET request |
| `load` | Fetch single record or list | `req({endpoint: 'load'})` |
| `save` | Create or update record | `req({endpoint: 'save', body: ...})` |
| `search` | Search with filters | `req({endpoint: 'search', body: ...})` |
| `delete` | Delete record | `req({endpoint: 'delete', body: ...})` |

### Nested Endpoints (Dot Notation)

Use dots to organize related endpoints:

```cfml
<cffunction name="load.users">
    <!--- Called via endpoint: 'load.users' --->
</cffunction>

<cffunction name="search.filters.status">
    <!--- Called via endpoint: 'search.filters.status' --->
</cffunction>
```

### Route Initialisation

After adding a new route CFC or renaming/adding functions in an existing route, you must re-initialise the application for Moopa to register the changes. Visit `/init` or restart the app server.

## Filter layouts on Moopa's layout

Pages on Moopa's own layout (the System pages, and project pages using `<cf_moopa_layout>`) use one of two filter layouts, built from `moopa.css` primitives (see `code/moopa/docs/design.md`). Do not invent a third, and do not use Tailwind or daisyUI classes there.

### Filters in the card header

The default, for a list with one to three controls (a search, maybe one select). Page actions (New, Re-initialise) go in the page header, not beside the filters.

```cfml
<div class="page">
    <div class="page-header">
        <div>
            <div class="eyebrow" x-text="summary()"></div>
            <h1>Orders</h1>
            <p class="page-lede">What's waiting to be picked.</p>
        </div>
        <div class="page-actions">
            <button type="button" class="btn btn-primary btn-sm" @click="addNew()"><i class="fa-solid fa-plus"></i> New order</button>
        </div>
    </div>

    <div class="card">
        <div class="card-header">
            <div class="cluster">
                <div class="input-icon" style="width: 18rem; max-width: 100%">
                    <i class="fa-solid fa-magnifying-glass"></i>
                    <input class="input input-sm" type="search" placeholder="Search orders" aria-label="Search orders" x-model="filters.term" @input.debounce.300ms="load()" />
                </div>
                <select class="select select-sm" style="width: 12rem" aria-label="Status" x-model="filters.status" @change="load()">
                    <option value="">All statuses</option>
                </select>
                <button type="button" class="btn btn-ghost btn-sm" @click="resetFilters()" :disabled="!hasActiveFilters()">Reset</button>
            </div>
        </div>
        <div class="table-wrap">
            <table class="table table-sm table-hover">…</table>
        </div>
        <div class="empty" x-show="!records.length"><i class="fa-solid fa-inbox"></i>No orders match.</div>
    </div>
</div>
```

### A filter sidebar

Only when the filters are a control panel: more than three controls, grouped sections, counts or explanations, or a faceted page where keeping the filters in view helps. `split` puts an 18rem aside beside the data from 1100px and stacks them below; the aside's title is always "Filters".

```cfml
<div class="split">
    <aside class="card">
        <div class="card-header"><div><h2 class="card-title">Filters</h2><p class="card-sub" x-text="`${records.length} shown`"></p></div></div>
        <div class="card-body stack">
            <div class="field">
                <label class="label" for="orders-search">Search</label>
                <input id="orders-search" class="input input-sm" type="search" x-model.debounce="filters.q" />
            </div>
        </div>
        <div class="card-footer"><button type="button" class="btn btn-ghost btn-sm" @click="resetFilters()">Reset filters</button></div>
    </aside>
    <div class="card">…</div>
</div>
```

## Frontend API Calls with req()

The `req()` function in Moopa's `moopa.js` (loaded by `moopa_layout`) calls backend endpoints.

### Basic Usage

```javascript
// GET request (no body)
const data = await req({ endpoint: 'load' });

// POST request (body present)
const result = await req({ 
    endpoint: 'save', 
    body: { name: 'John', email: 'john@example.com' } 
});
```

### Method Detection

- **No body** → GET request
- **Body present** → POST request

### req() Parameters

| Parameter | Type | Purpose |
|-----------|------|---------|
| `endpoint` | string | Backend function to call (e.g., 'load', 'save') |
| `body` | object | POST data → becomes `request.data` on backend |
| `route` | string | Override URL path (defaults to current page) |
| `q` | string | Search query → becomes `url.q` |
| `id` | string | Record ID → becomes `url.id` |
| `limit` | number | Result limit → becomes `url.limit` |
| `url_params` | object | Additional URL params |
| `handlesRefusals` | boolean | Pass `true` when displaying `reqError(error)` inline. Suppresses the toast only for a 4xx JSON response (except 401) marked `X-Refusal: true` with a nonblank `error` string. The promise still rejects. |
| `toastOnError` | boolean | `true` by default. `false` leaves the error toast to the caller, which explains the error its own way; a 401 still sends the browser to sign in |

## Data Flow: Frontend → Backend

```
Frontend                          Backend
─────────────────────────────────────────────
req({                            
    endpoint: 'save',            → cffunction name="save"
    body: {                      → request.data
        name: 'John',               request.data.name
        status: 'active'            request.data.status
    }
})
```

### ⚠️ JSON `null` values never reach `request.data`

A `null` in the request body is **dropped during deserialisation** — the key
simply does not exist in `request.data`, so `structKeyExists(request.data, "field")`
is `false` and a "save the cleared value" silently no-ops. The classic symptom:
clear a field in the UI, hit save, reload, and the old value is back.

```javascript
// WRONG — the backend never sees `address` at all:
this.record.address = null;
await req({ endpoint: 'save', body: this.record });

// RIGHT — send an empty value of the field's shape instead:
this.record.address = {};   // jsonb/object fields → {}
this.record.nickname = '';  // text fields → ''
this.record.tags = [];      // array fields → []
```

This bites hardest with object-valued controls (the address picker cleared
to `null` was a real production bug); plain text inputs naturally clear to
`''` and are unaffected. Rule: **never assign `null` to a model field that
must round-trip through `req()` — clear to the empty value of its type.**
If a backend endpoint genuinely needs "explicitly cleared" semantics,
send a separate flag (e.g. `clear_address: true`) rather than a null.

### Example: Save Endpoint

**Frontend (Alpine.js):**
```javascript
Alpine.data('edit_form', () => ({
    record: { id: '', name: '', status: 'active' },
    
    async save() {
        await req({ 
            endpoint: 'save', 
            body: this.record 
        });
    }
}));
```

**Backend (CFC):**
```cfml
<cffunction name="save">
    <!--- request.data contains the body from req() --->
    <cfreturn application.lib.db.save(
        table_name = "my_table",
        data = request.data
    ) />
</cffunction>
```

## Dynamic URL Slugs → arguments

For routes with slugs like `[customer_id]`:

**Route file:** `routes/admin/[customer_id]/profile.cfc`
**URL:** `/admin/abc-123/profile/`

```cfml
<cffunction name="load">
    <!--- arguments.customer_id = "abc-123" --->
    <cfquery name="qData">
    SELECT COALESCE(row_to_json(data)::text, '{}') as recordset
    FROM (
        SELECT * FROM customer 
        WHERE id = <cfqueryparam cfsqltype="other" value="#arguments.customer_id#" />
    ) AS data
    </cfquery>
    <cfreturn qData.recordset />
</cffunction>

<cffunction name="delete">
    <!--- Same: arguments.customer_id available --->
    <cfreturn application.lib.db.delete(
        table_name = "customer", 
        id = "#arguments.customer_id#"
    ) />
</cffunction>
```

## Complete CRUD Route Example

```cfml
<cfcomponent key="f47ac10b-58cc-4372-a567-0e02b2c3d479" open_to="security">

    <!--- List all records --->
    <cffunction name="search">
        <cfquery name="qData">
        SELECT COALESCE(array_to_json(array_agg(row_to_json(data)))::text, '[]') AS recordset
        FROM (
            SELECT #application.lib.db.select(table_name="customers", field_list="id,name,email,status")#
            FROM customers
            WHERE 1 = 1
            <cfif len(request.data.filter.status?:'')>
                AND status = <cfqueryparam cfsqltype="varchar" value="#request.data.filter.status#" />
            </cfif>
            <cfif len(request.data.filter.term?:'')>
                AND name ILIKE <cfqueryparam cfsqltype="varchar" value="%#request.data.filter.term#%" />
            </cfif>
            ORDER BY name
            LIMIT 100
        ) AS data
        </cfquery>
        <cfreturn qData.recordset />
    </cffunction>

    <!--- Load single record --->
    <cffunction name="load">
        <cfreturn application.lib.db.read(table_name="customers", id=request.data.id) />
    </cffunction>

    <!--- Create new record --->
    <cffunction name="create">
        <cfreturn application.lib.db.save(
            table_name = "customers",
            data = request.data
        ) />
    </cffunction>

    <!--- Save/update record --->
    <cffunction name="save">
        <cfreturn application.lib.db.save(
            table_name = "customers",
            data = request.data
        ) />
    </cffunction>

    <!--- Delete record --->
    <cffunction name="delete">
        <cfreturn application.lib.db.delete(
            table_name = "customers",
            id = request.data.id
        ) />
    </cffunction>

    <!--- Render page (no return = outputs HTML) --->
    <cffunction name="get">
        <cf_layout_default>
            <div x-data="customers_list" x-cloak>
                <!-- UI here -->
            </div>

            <script>
            document.addEventListener('alpine:init', () => {
                Alpine.data('customers_list', () => ({
                    records: [],
                    filters: { term: '', status: '' },
                    loading: false,

                    async init() {
                        await this.load();
                    },

                    async load() {
                        this.loading = true;
                        this.records = await req({ 
                            endpoint: 'search', 
                            body: { filter: this.filters } 
                        });
                        this.loading = false;
                    },

                    async save(record) {
                        await req({ endpoint: 'save', body: record });
                        await this.load();
                    },

                    async remove(record) {
                        await req({ endpoint: 'delete', body: { id: record.id } });
                        await this.load();
                    }
                }));
            });
            </script>
        </cf_layout_default>
    </cffunction>

</cfcomponent>
```

## File Upload Endpoint

Any route that renders a form with an editable file field needs a per-field upload handler. It answers with lib `file_upload`'s `answer()`, which starts or finishes the upload, naming the owner the route vouches for and the kinds of file it accepts — never reinvent the upload pipeline: the lib signs the URL for the file's own type and length, checks what arrived, and wires up the signed Cloudflare Worker thumbnail URL.

```cfml
<!--- Pattern: uploadFileToServerWithProgress.<field_id> --->
<cffunction name="uploadFileToServerWithProgress.profile_picture_id">
    <cfreturn application.lib.file_upload.answer(data = request.data, owner = "moo_profile:" & session.auth.profile.id,
                                                 kinds = "image", max_bytes = 20 * 1024 * 1024) />
</cffunction>
```

The function name suffix (`profile_picture_id`) must match the field id used in the form — Alpine's file control posts to `endpoint: 'uploadFileToServerWithProgress.<field_id>'` so a single route can host several upload fields without colliding.

> **Use `"#...#"` only when you're building a string — otherwise pass the value bare.** Write `data=request.data`, not `data="#request.data#"`. The wrapper is for interpolation or concatenation (`"%#term#%"`, `"/moo_file/#id#/file.jpg"`); around a single variable it does nothing, and for a struct/array/query it's a stringification footgun that survives only by CFML's single-`#...#` type pass-through — one stray character and it breaks the `type="struct"` contract.

The implementation lives in `code/moopa/lib/file_upload.cfc`. It runs in two legs: `start()` makes the `moo_file` and a URL signed for the file's Content-Type and Content-Length (the browser PUTs with exactly the `headers` it returns), and `finish()` checks the stored file's size, type and first bytes, then signs its thumbnail via `application.lib.cloudflare.signed_asset_url(..., kind='i', ...)` into `moo_file.thumbnail`. Don't write your own version of this; keep upload/signing behaviour centralised in the framework lib. A video for Cloudflare Stream goes the same way through `code/moopa/lib/video_upload.cfc` (`start()`, then `finish(video_id, owner, source)`, which hands the checked file to Stream), never through the `moo_video` service.

## Self-Edit Profile Recipe

Different shape from the CRUD example: the logged-in user edits their *own* record, not one identified by a URL slug.

```cfml
<cfcomponent key="<uuidgen>" open_to="logged_in">

    <!--- Upload handler for the user's profile picture: as in File Upload Endpoint above --->
    <cffunction name="uploadFileToServerWithProgress.profile_picture_id">
        <cfreturn application.lib.file_upload.answer(data = request.data, owner = "moo_profile:" & session.auth.profile.id,
                                                     kinds = "image", max_bytes = 20 * 1024 * 1024) />
    </cffunction>

    <!--- Load — uses session.auth.profile.id, not request.data.id --->
    <cffunction name="load">
        <cfset var profileId = session.auth.profile.id />
        <cfquery name="qProfile">
            SELECT COALESCE(row_to_json(data)::text, '{}') as recordset
            FROM (
                SELECT p.id::text, p.full_name, p.email, p.mobile,
                       signed_asset_url(mf.path, 'NEVER', 'i', 'width=240&height=240&fit=cover') AS picture_url
                FROM moo_profile p
                LEFT JOIN moo_file mf ON mf.id = p.profile_picture_id
                WHERE p.id = <cfqueryparam cfsqltype="other" value="#profileId#" />
            ) AS data
        </cfquery>
        <cfreturn qProfile.recordset />
    </cffunction>

    <!--- Save — same. Refresh session.auth.profile so the layout picks up changes --->
    <cffunction name="save">
        <cfset var profileId = session.auth.profile.id />
        <cfset var saveData = { id = profileId } />

        <!--- Allow-list editable fields explicitly; never pass request.data straight through --->
        <cfif structKeyExists(request.data, "full_name")>
            <cfset saveData.full_name = trim(request.data.full_name) />
        </cfif>
        <cfif structKeyExists(request.data, "mobile")>
            <cfset saveData.mobile = trim(request.data.mobile) />
        </cfif>

        <cfset application.lib.db.save(table_name="moo_profile", data=saveData) />

        <!--- Refresh the session profile so the app layout/avatar picks up the change without re-login --->
        <cfset session.auth.profile = application.lib.db.read(
            table_name = "moo_profile",
            id = profileId,
            field_list = "id,full_name,email,mobile,auth_type,profile_avatar_id,profile_picture_id,can_login,roles",
            returnFormat = "cfml"
        ) />

        <cfreturn { success: true } />
    </cffunction>

</cfcomponent>
```

Two points worth stressing:

1. **Allow-list fields on save.** Don't `data = request.data` — it lets the browser write fields the user shouldn't be editing (`can_login`, `roles`, `external_auth_id`). Copy each editable field explicitly into a fresh `saveData` struct.
2. **Refresh `session.auth.profile` after save.** The app layout reads from the session, not from the DB on every render, so without the refresh the avatar/name in the bottom-left menu stays stale until the user logs out and back in.

Use this pattern for app-owned profile routes such as `code/apps/{app}/routes/profile.cfc`.

## Frontend Patterns with Alpine.js

### Loading Data on Init

```javascript
Alpine.data('my_page', () => ({
    record: {},
    loading: true,

    async init() {
        this.record = await req({ endpoint: 'load' });
        this.loading = false;
    }
}));
```

### Parallel Data Loading

```javascript
async init() {
    this.loading = true;
    const [mainData, relatedData] = await Promise.all([
        req({ endpoint: 'load' }),
        req({ endpoint: 'load.related' })
    ]);
    this.record = mainData;
    this.related = relatedData;
    this.loading = false;
}
```

### Search with Filters

```javascript
async applyFilters() {
    this.loading = true;
    this.records = await req({ 
        endpoint: 'search', 
        body: { filter: this.filters } 
    });
    this.loading = false;
}
```

### Typeahead/Autocomplete Search

```javascript
async searchItems(term) {
    return await req({ 
        endpoint: 'search.items', 
        q: term,  // Available as url.q on backend
        limit: 10 
    });
}
```

## Returning Custom Responses

### Refusals

For a validation refusal, return a nonblank message the person can act on from the endpoint:

```cfml
<cfheader statuscode="422" />
<cfheader name="X-Refusal" value="true" />
<cfreturn { "error": "Enter a name." } />
```

In an Alpine dialog, bind the message with `x-text="error"` and clear it before retrying:

```javascript
this.error = '';
try {
    await req({ endpoint: 'save', body: this.form, handlesRefusals: true });
} catch (error) {
    this.error = reqError(error, 'Could not save the record.');
    return;
}
```

The optional second argument supplies fallback text. A 200 response containing
`success: false` resolves normally, so the caller must check that result itself.

### Success/Error Object

```cfml
<cffunction name="toggle">
    <cfif someCondition>
        <cfreturn {
            "success": true,
            "action": "added",
            "message": "Record added successfully"
        } />
    <cfelse>
        <cfreturn {
            "success": false,
            "message": "Operation failed"
        } />
    </cfif>
</cffunction>
```

### With New Record ID

```cfml
<cffunction name="create">
    <cfset var newRecord = application.lib.db.save(
        table_name = "my_table",
        data = request.data,
        returnFormat = "cfml"
    ) />
    <cfreturn {
        "success": true,
        "id": newRecord.id,
        "message": "Created successfully"
    } />
</cffunction>
```

### New Records and Server-Side Mutation

`application.lib.db.getNewObject()` returns serialized JSON by default. If route code needs to modify the returned object before returning it, request CFML explicitly.

Preferred pattern: pass route defaults through `data` and request CFML.

```cfml
<cffunction name="new">
    <cfreturn application.lib.db.getNewObject(
        table_name = "moo_profile",
        data = {
            app_name = application.app_name ?: "hub"
        },
        returnFormat = "cfml"
    ) />
</cffunction>
```

If you already have the object and need to mutate it server-side, it still must be CFML:

```cfml
<cfset var record = application.lib.db.getNewObject(
    table_name = "my_table",
    returnFormat = "cfml"
) />
<cfset record.status = "draft" />
```

Do not mutate the default JSON/string return from `getNewObject()`. That causes Lucee errors such as `Can't assign value to an Object of this type [String] with key [...]`.

## Quick Reference: Accessing Data

| Frontend | Backend |
|----------|---------|
| `body: { name: 'John' }` | `request.data.name` |
| `body: { filter: { status: 'active' } }` | `request.data.filter.status` |
| URL slug `[id]` | `arguments.id` |
| `q: 'search term'` | `url.q` |
| `id: 'abc-123'` | `url.id` |
| `limit: 50` | `url.limit` |

## Null-Safe Access Pattern

Use Elvis operator for optional data:

```cfml
<cfset var status = request.data.filter.status ?: '' />
<cfset var limit = url.limit ?: 100 />
<cfset var term = request.data.term ?: '' />
```
