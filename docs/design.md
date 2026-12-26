# Design

Every Moopa page, the System pages and a project's own, shares one design: one hand-written stylesheet of design tokens, primitives and components, a little vanilla JavaScript with Alpine, and Font Awesome icons. There is no Tailwind, daisyUI or build step. A project makes it its own with a **theme**: a small stylesheet of token overrides. So the System pages and the project's pages look the same, and each project still looks like itself.

| File | What it is |
|---|---|
| `static/moopa.css` | Tokens, then primitives and components, then the shell (sidebar, profile menu, mobile drawer) |
| `static/moopa.js` | `req()`, `reqError(error)`, `window.toast()`, `loadFilters`/`saveFilters`/`clearFilters`, `getInitials`, `prettyDate`, the shell's behaviour, and the components: Alpine behaviour for inline form markup (the `moopa-components` skill) |
| `static/vendor/alpine-3.17.5/` | Alpine and its focus plugin |
| `static/vendor/fontawesome-free-7.3.1/` | Font Awesome Free: solid, regular and brands |
| `tags/moopa_layout.cfm` | The page shell that loads all of the above |
| `lib/system.cfc` | `stylesheets()` (the `<link>`s every page loads), `staticUrl()`, `navHtml()` and `currentRoute()` (the sidebar's menus), `solidIcon()`, `avatarUrl()` |

Moopa serves `static/` itself, answered before the session or database is touched: see [Serving the static files](#serving-the-static-files).

## The layout

```cfml
<cf_moopa_layout title="Orders">
    <div class="page">
        <div class="page-header">
            <div>
                <div class="eyebrow">12 open</div>
                <h1>Orders</h1>
                <p class="page-lede">What's waiting to be picked.</p>
            </div>
            <div class="page-actions"><button class="btn btn-primary btn-sm">New order</button></div>
        </div>
        <div class="card">…</div>
    </div>
</cf_moopa_layout>
```

| Attribute | Default | |
|---|---|---|
| `title` | | The page's title, after the project's in the browser tab |
| `current` | this route | The route to mark current in the menus |
| `navs` | every nav file, by name | Nav files to show in the sidebar, in order |
| `head` | | HTML for `<head>` after the stylesheets: one page's extras (the project's theme is loaded for every page already) |
| `density` | `compact` | `compact` desk density, or `comfortable` |
| `chrome` | `true` | `false` hides the sidebar, for a page shown in a frame or dialog |

The sidebar shows the app's menus, then, for a sysadmin, a dividing line and a System group with Moopa's pages from `sysadmin_nav.json` (never one of the app's navs). It opens by itself on a System page. A sysadmin's profile menu has Re-initialise. The System pages call the layout as `<cfmodule template="/moopa/tags/moopa_layout.cfm">`, so no project tag of the same name can stand in for it there.

The sidebar is dark, so its icons are always solid: `application.lib.system.solidIcon()` turns any style (`fat`, `fal`, `far`, `fad`, sharp ...) into `fa-solid` and keeps brand icons as `fa-brands`. System pages use the project's icon stylesheet. With bundled Free, choose names available in Free.

`application.lib.system.navHtml(items, current)` renders nav items as the sidebar's rows, with those solid icons, the current route marked and the groups holding it open; `currentRoute()` gives the route to mark (this request's, or one passed in). `moopa_layout` renders its menus with them, and a project's own shell layout uses them inside its `moo-shell-nav` too, so its menus match:

```cfml
<nav class="moo-shell-nav">#application.lib.system.navHtml(navs.primary, application.lib.system.currentRoute())#</nav>
```

An item is `{ title, icon, route }`, or a group of them (`items`). Two more kinds shape a menu a layout builds itself: `{ section: "My work" }` is a heading over the rows after it (`moo-shell-section-title`, hidden in the collapsed rail), and `{ divider: true }` a line. An item's own `current` (`true` or `false`) overrides matching its route, for a layout that knows the current page better than the route does: a record's detail page marks its list's row.

The page is a column one viewport tall, and the shell (`moo-shell-root`) fills what is left of it. Anything a layout renders above the shell as a child of `<body>` (an impersonation banner, a strip naming a test environment, the mobile bar) keeps its own height, and the content scrolls inside the shell, never the page.

The profile button shows the signed-in profile's picture (its avatar, else its picture) from `application.lib.system.avatarUrl()`, a small square image through the signed-assets Worker, kept in the session for 15 minutes. The picture lies over the initials and removes itself if it fails to load, so the initials show when there is no picture, files are not set up, or the image cannot be fetched.

## Theming

### Three layers, loaded in this order

| Layer | Owner | What goes in it |
|---|---|---|
| `moopa.css` | Moopa | Default tokens, primitives, components and the shell. Fixed once, for every project. |
| The project's **theme** (`theme.css`) | The project | Only `:root { … }` token overrides: its accent, font, sidebar colours, radii. |
| The project's own CSS | The project | Only what Moopa doesn't have: that project's own screens (a kiosk, a docs page). Never a copy or override of Moopa's rules. |

`application.lib.system.stylesheets()` returns the `<link>` tags for the first two layers and the icons, in order. `moopa_layout` puts it in `<head>`; a project's own layout puts it there too, followed by the project's own CSS, so the System pages and the project's pages load the same stack:

```cfml
<head>
    ...
    #application.lib.system.stylesheets()#
    <link rel="stylesheet" href="/_static/app.css?#assetVersion#" />   <!--- the project's own extras, if any --->
</head>
```

### Configuring the theme

In the project's `Application.cfc`, `onApplicationStart` (it may differ per app, as `APP_NAME` is known there):

```cfml
<!--- Every key is optional --->
<cfset application.moopa_theme = {
    icons:  "https://kit.fontawesome.com/<kit>.css",
    css:    [ "/_static/theme.css", "/_static/theme-www.css" ],
    logo:   "/_static/images/logo.png",
    favicon: "/_static/images/favicon.png",
    banner: "/shared/tags/environment_strip.cfm"
} />
```

- **`icons`**: a Font Awesome kit or other icon CSS. Unset, Moopa's vendored Font Awesome Free (solid, regular, brands) loads. A Pro kit makes Pro icon names work on the System pages too.
- **`logo`**: the project's logo for the dark sidebar and mobile bar, shown instead of its name (`moo-shell-logo`, 3.25rem tall). Pick the version made for dark backgrounds. A project's own shell layout shows the same file.
- **`banner`**: a template (a path Lucee can include) rendered as the first thing in `<body>` on every Moopa page, `moopa_layout`'s and `moopa_bare`'s, for a strip each page carries, such as one naming a test environment. It sits above the shell or the status page, which fills the rest of the window. A page in a frame (`chrome="false"`) leaves it out, as the page around the frame shows it. It renders on the status pages too, which may be reporting a failed database or session, so it reads neither; one that fails there is left out rather than taking the status page down with it. `application.lib.system.banner()` returns it, for a project's own shell layout.
- **`css`**: the theme files. Unset, Moopa loads `/_static/theme.css` and then `/_static/theme-<app>.css` (for example `theme-www.css`) when they exist, so a project with one theme needs no configuration at all. Each is versioned by its content, so browsers keep it until it changes.
- **`favicon`**: the browser-tab icon, linked from every Moopa page (the app's, the System pages, sign-in and the status pages). Unset, Moopa links `/_static/favicon.svg` when it exists, so a project that names its icon that needs no configuration. An SVG scales to every size; pick one that reads on both light and dark tabs.

### What a theme sets

```css
/* code/www/_static/theme.css */
:root {
  --signal:         oklch(66% 0.190 45);   /* the accent */
  --signal-deep:    oklch(58% 0.185 45);
  --signal-press:   oklch(50% 0.175 45);
  --signal-soft:    oklch(96% 0.025 45);
  --signal-subdued: oklch(85% 0.090 45);
  --shell-signal:   oklch(74% 0.150 50);   /* the accent on the dark sidebar */
  --font-sans: Inter, "SF Pro Text", "Segoe UI", ui-sans-serif, system-ui, sans-serif;
  --font-features: "ss01", "cv05", "tnum";
}
```

- `--signal` is the one vivid colour, used for state only: the current menu item, focus, links, selected and primary actions. Focus rings derive from it, so re-branding it re-brands focus too. Set its family together: `-deep` (links, text on soft), `-hover` and `-press` (primary buttons under the pointer and pressed; `-hover` defaults to `-deep`), `-soft` (selected backgrounds), `-subdued` (borders).
- **A light accent** (a yellow, a pale green): text on it must be dark, so set `--on-signal` (text on primary buttons) to a dark brand colour; keep `--signal-deep` dark enough to read as text on white (4.5:1); set `--signal-hover` to a slightly deeper tone of the accent, not to `-deep`; and point the focus tokens (`--focus-ring`, `--focus-ring-strong`, `--focus-halo`) at `-deep` so focus stays visible.
- `--font-sans` names the font, `--font-features` its OpenType features. Headings and card titles are set in `--font-heading` (the same font unless a theme names a display face) at `--heading-weight`, with `--heading-tracking` their letter-spacing. Moopa loads no web font; a theme that wants one loads it itself (an `@import` or `@font-face` in its theme file).
- The sidebar is a darker panel than the page, for contrast. It has its own tokens (`--shell-bg`, `--shell-bg-raised`, `--shell-line`, `--shell-edge`, `--shell-ink`, `--shell-ink-secondary`, `--shell-ink-mute`, `--shell-signal`, `--shell-danger`); inside the sidebar and the mobile bar the page tokens point at them, so every primitive used there follows. Override the `--shell-*` tokens to re-colour the panel, for example to a light one.
- The page's containers (`card`, `section`, `metrics`, `row-card`) fill with `--card-bg` and edge with `--card-border`, defaulting to `--surface` and `--hairline`. A theme that puts soft-filled cards on a lighter page sets `--card-bg` to the fill and `--card-border` to `transparent`; controls, dialogs and menus keep `--surface`, so a field inside a card stays the lighter surface.
- A field (`input`, `select`, `textarea`, a combobox, a signature pad) and a plain button fill with `--control-bg` and edge with `--control-border`, defaulting to `--surface` and `--hairline-strong`. A theme whose controls read by their fill alone sets `--control-border` to `transparent` and `--control-bg` to the fill. A control takes its ground from what it sits on: inside a `card`, `section`, `metrics` or `row-card`, a tinted alert (`alert-info`, `alert-success`, `alert-warning`, `alert-danger`) or a `callout`, it fills with `--card-control-bg`, and on what paints `--surface` (`modal`, `drawer`, `dropdown-menu`, `toast`, a plain `alert`) with `--surface-control-bg`, wherever that sits in the page. Both are `--control-bg` unless the theme sets them: a theme with soft-filled cards and soft-filled controls names the lighter surface for cards, so a field never disappears into its card. A page block that paints its own ground (a tinted panel) sets `--control-bg` on itself the same way. Tick boxes, radios, chips and the dropzone keep their edge: they are read by it.
- A plain badge edges with `--badge-border`; the coloured badges and alerts with their colour's `-border` token (`--success-border`, `--signal-subdued` and so on). Set them to `transparent` for badges and alerts that are their tint alone.
- The small labels (`eyebrow`, table and grid heads, `stat-label`, `metric-label`, `kv-label`, the sidebar's section titles) are upper case with wide letter-spacing. `--caps-transform: none` with `--caps-tracking: 0` sets them in sentence case.
- The sign-in page's dark panel groups the logo and the welcome mid-panel, level with the form beside them. `--auth-brand-align: space-between` puts the logo at its top and the welcome at its foot instead. It takes any `justify-content` value; a phone shows only the logo, so nothing changes there.
- Outside the sidebar, the brand logo sits on `--brand-bg` (the status pages' brand tile, System → Theme's logo preview), with `--brand-ink` for the project's name when there is no logo. They default to the sidebar's `--shell-bg` and `--shell-ink`, so a logo made for the sidebar reads there too. A logo that reads on the page as well can drop the tile: `--brand-bg: transparent` and `--brand-ink` a page ink such as `var(--ink)`.
- Everything else is a token too: ink and paper, semantic colours, radii, shadows, spacing, control sizes and density (`[data-density="compact"]`), z-index, chart series. Read the `:root` block at the top of `moopa.css`.

### Seeing it

**System → Theme** (`/sysadmin/theme`) shows a project's design as it renders. **Tokens** lists every token in `moopa.css`'s `:root`, grouped as the file groups them, with Moopa's default beside the project's value and each override marked. **Components** shows each primitive live with the project's theme applied, and the markup to copy. Check a theme change there before shipping it.

### Status pages

`tags/moopa_status.cfm` is the page for a 404, 403 or 500, in Moopa's design with the project's theme and logo: `<cf_moopa_status code="404" />`. A project with its own error pages replaces it with a `moopa_status.cfm` of its own ([errors.md](errors.md)). It sets the status and renders in `tags/moopa_bare.cfm`, a page of its own (no shell, no database or session reads), so the 500 page still renders when those are what failed. The sign-in pages ([signin.md](signin.md)) render in `moopa_bare` too, in its split layout: `welcome="…"` (and `welcomeText`) puts a brand panel in the project's shell colours beside the body (`.auth-*` in `moopa.css`). Moopa's error handler uses it for a 500; a project's `route.cfm` uses it for its 404 and 403 (`route` names the page asked for, which a 403 shows).

### Rules

1. A theme overrides tokens, never rules. If a theme needs a rule changed, the rule should read a token: add the token to Moopa.
2. Route markup uses Moopa's classes and tokens, never a colour literal or a utility class.
3. A component a second project could use belongs in `moopa.css`, not a project's CSS. Project CSS is for that project's own screens.

### Moving a project onto it

From a copied stylesheet (a project with its own `basic.css` and `shell.css`):

1. Put the project's real differences in `theme.css`: compare its `:root` with Moopa's; usually only the accent and the font differ.
2. Put what only that project has in its own CSS (`app.css`); drop every rule Moopa already has.
3. Its layout loads `system.stylesheets()` then `app.css`, renders its menus with `system.navHtml()`, uses `system.avatarUrl()`, and keeps the shell markup Moopa's layout uses (`moo-shell-*`). Moopa's `moopa.js` drives the shell.
4. A project with its own copy of the components (a `components.js` registering `comboSingle`, `fileUpload`…) loads `system.staticUrl('moopa.js')` before Alpine instead, and deletes its copy. Moopa's `fileUpload` dispatches `files-uploading`, `file-uploaded` and `files-uploaded`; `adminList` keeps its filters itself, without Alpine's persist plugin. Components only that project uses stay in its own script.
5. Compare screenshots of every page before and after.

From Tailwind and daisyUI: theme first, then page by page. Map daisyUI's theme colours to tokens in `theme.css` (`primary` to `--signal`, `base-100`/`base-200` to `--surface`/`--canvas`, `base-content` to `--ink`), move the shell to `moopa_layout` or a layout loading `system.stylesheets()`, then rewrite each page's utility classes as Moopa primitives (`card`, `btn`, `field`, `table`, `stack`, `cluster`, `row`…). A page can keep Tailwind's stylesheet loaded after Moopa's until it is rewritten; remove the Tailwind build when the last page is done. A project with several apps (hub, www, agent) gives each its own `theme-<app>.css` where they look different, and shares `theme.css` where they don't.

## Primitives

The class list is the stylesheet's own sections; read them before writing markup, and add a primitive only when a second page needs it (page-specific styles go in a `<style>` block on that page, using tokens).

- **Layout:** `page`, `page-header` (`page-lede`, `page-actions`), `stack`, `cluster`, `row`, `split` (`split-end` puts the aside on the right), `auto-grid` (`--auto-min`)
- **Content:** `card` (`card-header`, `card-title`, `card-sub`, `card-body`, `card-footer`), `stat`, `table` (`table-sm`, `table-hover`, `table-clickable`, `table-fixed`, `table-top`, `cell-main`, `cell-sub`, `actions`, `row-action`), `grid-row` (rows that line up like a table, for trees), `list-rows`, `kv-grid`, `empty`, `skeleton` (a placeholder block shaped like the content still loading; size it where it is used), `code-block`, `code-inline`
- **Controls:** `btn` (`btn-primary`, `btn-ghost`, `btn-danger`, `btn-danger-solid`, `btn-sm`, `btn-xs`, `btn-icon`), `chip`, `field`, `label`, `help`, `input`, `select`, `textarea`, `input-icon`, `input-group`, `switch`, `checkbox`, `radio`, `option`
- **Status:** `badge` (`-success`, `-warning`, `-danger`, `-info`, `-signal`, `-outline`), `dot`, `avatar` (`avatar-sm`, `avatar-lg`, `avatar-logo`), `alert`, `eyebrow`
- **Overlays:** `modal` (a native `<dialog>`: `showModal()` and `close()`; `modal-sm`, `modal-lg`, `modal-xl`, `modal-full`, `modal-header`, `modal-body`, `modal-body-frame`, `modal-footer`), `dropdown` (a native `<details>`; `dropdown-menu-panel`, `dropdown-scroll`), `drawer` (`drawer-backdrop`, `drawer-header`, `drawer-body`), `tabs` (`tab-count`, `.is-attention`), toasts
- **Components:** `combo` (a combobox: `combo-shell`, `combo-chip`, `combo-tools`, `combo-list`, `combo-option`, `combo-group`, `combo-empty`), `dropzone` and `file-list` (`file-item`, `file-icon`, `file-body`, `file-name`, `file-meta`, `file-status`, `file-actions`, `progress`), `sort-list` (`sort-item`, `grip`), `section` (`section-header`, `section-body`), `metrics` (`metric`, `metric-label`, `metric-value`), `stepper`, `signature`, `editable`, `row-list`/`row-item`, `row-card`, `note-list`, `callout`, `swatch`, `terms`, `chart-wrap`, `range-presets`
- **Helpers:** `num`, `money`, `prose`, `kbd`, `field-w-xs`…`field-w-lg`, `input-narrow`, `textarea-auto`, `btn-ink`, `btn-touch`, `card-flat`, `chip-wide`, `chips-alpha`, `table-airy`, `split-wide`, `mt-1`/`mt-3`/`mt-4`

Their behaviour (search a combobox, upload a file, drag to sort) is in `moopa.js` too: `comboSingle`, `comboMany`, `fileUpload`, `sortList` and the rest, which a page binds to its own inline markup. **System → Components** (`/sysadmin/components`) shows each one live with the markup to copy; the `moopa-components` skill is the same contract for agents. Behaviour a second project could use belongs there, not in a project's script.

A dialog driven by an Alpine flag follows it with `x-effect="open ? ($el.open || $el.showModal()) : ($el.open && $el.close())" @close="open = false"`, so Esc and the backdrop keep the flag in step.

## Serving the static files

`application.lib.system.staticUrl(path)` gives the URL of a file under `static/`, such as `staticUrl('moopa.js')`. A path that isn't a file Moopa serves throws `moopa.static.notFound`. Only files with a known extension are served (`css`, `js`, `woff2`, `svg`, `png`, `txt`).

By default a file is at `/_moopa/static/{path}`, with `?v=` from the content of `moopa.css` and `moopa.js`. Versioned URLs and the `vendor/` folders are cached for a year.

### Anonymous static files

A project whose pages shouldn't say what framework serves them sets a path for Moopa's static files in its `Application.cfc` pseudo-constructor:

```cfml
<cfset this.moopa_anonymous_static_path = "/_ui" />
```

Each file is then at `{path}/{hash}.{extension}`, named by the start of its content's SHA-256: `/_ui/3f9a1c2b7e4d0a51.css`. A changed file has a new name, so every URL is cached for a year. A stylesheet's relative `url()`s (Font Awesome's fonts) are rewritten to the names of the files they point at, and a relative `url()` that isn't a file Moopa serves stops the file's URL being given, with `moopa.static.unresolvedUrl`. `/_moopa/static/` isn't served at all.

The setting is read at start. A value that isn't a path of plain segments (`/_ui`, `/assets/ui`, no trailing slash), or that names a folder of the web root, which the web server would answer first, stops the app starting with `moopa.config.invalidAnonymousStaticPath`. Choose a path no route uses either. In development the names are worked out again whenever a file under `static/` changes.

The files themselves don't name the framework either: nothing under `static/` says "moopa", and `moopa.js` keeps its browser storage under `filters:v1:` and `admin-list:` keys. `scripts/test_static_files.sh` checks both. What still shows is the markup itself: Moopa's class names (`moo-shell`…) and the System pages' routes.

### Upgrading

- Nothing to do to keep serving at `/_moopa/static/`.
- `staticUrl()` now throws for a file `static/` doesn't have, where it used to give a URL that answered 404: a layout that names a file Moopa doesn't ship fails loudly.
- `moopa.js` keeps saved filters (`loadFilters`/`saveFilters`) and `adminList`'s remembered state under new keys, so each browser starts once from the defaults again.

## Updating a vendored library

Download the release from npm (`npm pack alpinejs@<version>`), copy the minified build into a new `static/vendor/<name>-<version>/` folder with its licence, point `moopa_layout.cfm` at it, and delete the old folder. The version in the folder name is what lets browsers cache the files for a year.
