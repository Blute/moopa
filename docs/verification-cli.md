# Checking changes with `verify`

`code/moopa/scripts/verify` runs a project's working tree, uncommitted edits included, against a real engine
and database of its own. Change a file, send a request as a named person, and read the answer and the rows it
changed. Nothing it does reaches a development or hosted database.

Run it from the project root. It needs Python 3.12 or later, Git and a local Docker engine. Follow the operator's
rules on temporary databases.

```sh
./code/moopa/scripts/verify up
./code/moopa/scripts/verify try /orders/ load --as buyer
./code/moopa/scripts/verify try /orders/ save --as buyer --data '{"reference":"A-1"}'
```

```
buyer on hub: POST /orders/, endpoint save: HTTP 200 application/json (12 ms)
{"id":"0199..."}
body: /home/you/.local/share/moopa-verification/shop-1a2b3c4d/bodies/2.json (61 bytes)
db: 1 row changed
  + orders 0199... {reference: "A-1", created_at: "2026-01-01T00:00:00+00:00"}
```

| Command | What it does |
| --- | --- |
| `up [--rebuild] [--empty] [--subnet CIDR]` | Starts this worktree's stack, or reuses it. Prints the commits it runs and each app's address |
| `try <path> [endpoint] --as <actor or anon>` | Sends one request and prints the answer, a failure's message and line, and the rows changed |
| `look <path> --as <actor or anon>` | Opens a page in a browser and prints what went wrong on it |
| `reset` | Puts the database back to its seed. Sessions stay |
| `reseed` | Rebuilds the database from the table definitions and the fixture |
| `init` | Re-initialises every app and checks the schema against the database |
| `sql [query]` | Runs SQL, given or from standard input, in this stack's database only |
| `logs [--tail N]` | Prints the engine's log |
| `list` | Lists every verification stack on the machine, `disposable.py`'s too, and marks those whose worktree is gone |
| `down` | Removes this worktree's stack. `down <name>` and `down --stale` list what they would remove, and remove it with `--yes` |

Each Git worktree has one stack, named after its folder. Commands in one worktree take turns, so parallel agents never
see each other's rows in a result. For separate data, use separate worktrees.

## Requests

`--as` is required, so a check never passes only because it ran as a sysadmin. `anon` is a new visitor each time.
As with a page's `req()`, a request without a body is a GET and one with a body is a POST, whichever endpoint it names.
Give a body with `--data` (JSON, or `-` for standard input), or repeat `--form name=value` for a form post. For a POST
with nothing to say, give `--data '{}'`. The first line printed shows the method and the endpoint that ran.

- `--app <name>` sends it to another app, signing the actor in there first. Profiles belong to one app.
- `--reset` restores the seed first. `--no-diff` leaves out the rows.
- Redirects are shown, not followed. The exit code is 1 when the answer is a 5xx, when there is none, and when a named
  actor is sent to sign in (or gets a 401), as the check then didn't run as that person. A refusal such as a 409 or 422
  is an answer: check for it. Nothing is ever sent twice.
- Long answers are cut short. The `body:` file has all of it, for the last 20 answers.
- Values named as credentials (a password, token, key, cookie or device id, in rows, JSON, forms, addresses or error text)
  print as `[hidden]`, as do the stack's own keys and session cookies. A secret under an ordinary name can't be
  recognised. The `body:` file and `verify sql` show everything.

The rows are the net change since just before the request, from a journal that triggers keep. Cascades and changes made
by triggers are included. Rolled-back work is not. An update that writes the same values says so, and a row deleted and
inserted again is one change. Equal rows of a table without a primary key are counted one by one. Two things are said
rather than guessed: a truncation, whose rows aren't listed, and a table whose writes don't follow from one another.

The list is everything committed between the request and the end of its answer, whoever wrote it. So it can include a
browser's or a background job's work, and it misses what the request's own background work (a `cfthread`) commits
later. Look for that with `verify sql`. Sessions and sign-in requests aren't recorded.

## Pages in a browser

For automated UI verification, use `look` to open the running app and follow the
[browser skill](../.agents/skills/moopa-browser/SKILL.md) through the interaction.
A passing test against a template or mock server does not verify the application layout or wiring.

`look` needs [agent-browser](https://agent-browser.dev): `npm install -g agent-browser && agent-browser install`.

```sh
./code/moopa/scripts/verify look /orders/ --as buyer --width 390
```

It starts a fresh browser with the session `try` uses, then prints where the page ended up and:

- console errors and uncaught page errors
- requests to the stack that answered 4xx or 5xx, or never answered
- requests to a `localhost` address that isn't one of the stack's apps, such as one missing the port
- sideways scrolling of the document or of the shell that holds Moopa's pages, and what sticks out. A table or other
  part that scrolls by itself is fine.

These errors exit 1. An `INCONCLUSIVE` result also exits 1, for example if the browser cannot answer,
a protected page redirects to login, or a fresh visit never settles within 10 seconds.
`UNVERIFIED (assets)` means a request outside the stack failed, an active stylesheet was missing,
or a font was loading or failed. That alone leaves the exit code at 0. Structural checks cannot prove
an icon or typeface rendered correctly. Keep the isolated proxy closed.

Use `--width` from 320 to 3840 CSS pixels (default 1280). Fresh visits keep the height at 844 CSS
pixels so breakpoint comparisons vary only the width. `--app` works as for `try`.
Each visit saves a private viewport screenshot. When content extends below the viewport, a second
overview temporarily increases the browser height up to 4096px and restores it. Height-sensitive
layouts can change in the overview. For long lists or nested scrollers, scroll to the control and
capture the viewport again.

### Inspect the open page

After a click, wait for the result you want to inspect, then run:

```sh
./code/moopa/scripts/verify look --current --as buyer
```

For a deliberate business refusal, start a fresh visit, submit once and use
`look --current --as buyer --expect-refusal save` (replace `save` with the endpoint).
The last GET or POST to that endpoint on the current page must return 409 with `X-Refusal: true`.
For example, use `--expect-refusal delete` for an adminList delete sent with an ID and no body.
Earlier failures still count. Check the visible reason and unchanged state yourself.
Browser history cannot tell which click made the request.

Use the same app and actor. This selects their open browser, without navigating, resizing, changing
cookies, waiting for network idle or applying working-tree edits. Verify the displayed identity if
you changed accounts. Console and request history can include earlier actions. Each capture gets
its own filename so you can compare states. Start a fresh visit with a path to check a new edit.

- The browser stays open to click through the page. `look` prints the command to go on with,
  `agent-browser --config <file>`. Keep its `--config`: it names the session and holds its limits. Each actor on each app
  has a browser of its own, which the next fresh visit replaces. `--close` closes it afterwards, and `down` closes them all.
- `reset` and `reseed` sign the open browsers in again on the restored database, with the roles it gives them. The page
  on show isn't reloaded.
- The browser runs on your machine, not on the stack's closed network. It reaches only the stack's gateway, as its proxy,
  and only the stack's hosts (`--allowed-domains`). Those are added safeguards and not an operating system firewall.

## What an edit does

The next command compares the files with the last ones it ran and does only what they need:

| Edited | Before the next request |
| --- | --- |
| Views, tags, scripts, styles | Nothing |
| An existing `.cfc`, or a `.json` file under `code/` such as a menu | `?init` on every app |
| `code/www/.cfconfig.json` | The engine restarts |
| A route file added, removed or renamed; anything in a `tables` folder; `config/sql/`; the fixture; the cast | A reseed, which says so and discards rows changed since |
| The apps or the database image | It asks for `verify up` |
| The Dockerfile or what it installs | Nothing until `verify up`, which builds with Docker's cache |

The message says which kind of file caused a reseed. If only some apps could be re-initialised, the next command does all
of them again, even when the edit has been taken back.

A reseed always starts from an empty database: the initial SQL, the schema, a restart, every app started, then the
fixture once. It fails unless the schema preview then says `NOTHING TO DEPLOY`. The result is copied to a second
database, `seed`, which `reset` restores. Changes made by `try` or `sql` never reach the seed.

A fixture that grants access to a single endpoint needs `verify reseed` after that endpoint is added to an existing
route file.

## The project's settings

`config/verification.json` is optional. Without it: `postgres:18`, the `hub` app, no fixture, and one actor, `admin`.

```json
{
  "database_image": "example-postgres:18",
  "fixture": "config/sql/verification/orders.sql",
  "apps": ["hub", "shop"],
  "cast": {
    "staff": { "app": "hub", "email": "staff@example.com" },
    "buyer": { "app": "shop", "email": "buyer@example.com" }
  }
}
```

- **`database_image`** needs PostgreSQL 18, the extensions `config/sql/moopa_init.sql` creates and a
  `uuid_generate_v7()` function, which stock `postgres:18` doesn't have. `verify` never fetches an
  image named here: build it, or `docker pull` it, first. It fetches only the default `postgres:18` and its Caddy image.
- **`apps`** are folders under `code/apps`, and must include `hub`. The project's `Application.cfc` must choose the app
  from the request's host and `<APP>_BASE_URL`, as Moopa Starter's does.
- **`cast`** are the people who can be named with `--as`. The fixture gives each a profile in their app with
  `can_login`. `admin@example.com` is the configured sysadmin and needs no profile. Use example.com addresses only.
- **`fixture`** is loaded once into an empty database, so it needn't be repeatable. It runs with the setting
  `moopa.disposable` on, which it should insist on:

  ```sql
  DO $$ BEGIN
      IF current_setting('moopa.disposable', true) IS DISTINCT FROM 'on' THEN
          RAISE EXCEPTION 'This fixture is for a disposable database';
      END IF;
  END $$;
  ```

- **`fixture_setting`** names a second setting to turn on, for a fixture that still checks for its own.

Before building, `verify` checks that Docker would not be sent an environment file (`.env`, `.env.local`,
`production.env` and the like, but not `.env.example`) from anywhere in the project. If it would, the command names the
file and stops. `.dockerignore` decides, or `Dockerfile.dockerignore`, which replaces it. A plain `.env` line covers the
project's root only. Exclude the reported path, or use separate `**/.env*` and `**/*.env` lines for common lowercase names.

Keep the settings file, and Moopa's `scripts`, `docs` and `.agents`, out of the image with `.dockerignore`.

## What it runs, and its limits

- The engine and database are on an internal Docker network with no published ports and no way out: no hosted database,
  storage, email or other API can be reached. A small Caddy container joins that network to one port on `127.0.0.1`.
  Every app is at `http://<app>.localhost:<port>/`, which browsers treat as secure, so `Secure` cookies work.
- `code/` is mounted read-only. The project's `.env` is never read, and a tree with an environment file inside `code/` is
  refused, as is a link that is broken or leads outside it. Settings an app needs from `.env` are not there.
- Only a local Docker engine and its own builder are used. A remote `DOCKER_HOST` or context is refused, a selected remote
  builder is ignored, there is no other builder to fall back on, and nothing runs when `APP_ENVIRONMENT` is `production` or `staging`.
- Cookies, generated passwords and answers are in `~/.local/share/moopa-verification/<stack>`, readable only by
  you. Anyone who can use Docker can also read a container's settings.
- The engine runs in development mode, as a local stack does. For the production mode a hosted app runs in, check the
  commit with [`disposable.py`](disposable.md).
- The database is in memory. After Docker restarts, `verify up` rebuilds it.
- Containers, networks and folders are changed only when they are labelled as this worktree's. Anything else with the
  stack's name, such as a `disposable.py` run, is left alone and named.
- `down` refuses a stack that anything else is attached to, such as a preview adapter, and says what.

If a file can't be read by the engine's user, the command names it. On Linux, `verify up` then runs the engine as you.

`python3 scripts/test_verify.py`, from Moopa's root, checks these promises against a small sample project.
