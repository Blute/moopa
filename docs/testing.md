# Permanent tests with `test`

`code/moopa/scripts/test` runs a project's permanent tests. Moopa supplies the runner, the database, the helpers and
the report, so a new test is one file with its starting data and its checks. A project never writes a runner.

Most work needs no permanent test. Decide with [what to verify and what to keep](conventions.md#what-to-verify-and-what-to-keep),
and use [`verify`](verification-cli.md) for one-off checks, pages included.
A whole journey in a browser is an [end to end test](end-to-end-tests.md), which only runs when the user agrees.

Run it from the project root. It needs Python 3.12 or later and Git, a local Docker engine for server tests and Node 24 for script tests.

```sh
./code/moopa/scripts/test orders             # one feature
./code/moopa/scripts/test orders/totals.server.cfm
./code/moopa/scripts/test --changed          # what this branch affects
./code/moopa/scripts/test --all
```

Run the feature while you work. Run `--all` on the final commit before asking to merge, and give its last line in the
pull request.

## Adding a test

The folder is the feature and the end of the file's name is the kind:

```txt
tests/orders/totals.server.cfm     a server test
tests/orders/labels.script.mjs     a script test
tests/shared/server.cfm            the project's own helpers, included before each server test
tests/features.json                which code affects which feature
```

| Kind | For | Runs |
| --- | --- | --- |
| Server | What an endpoint does, who may use it, a library's rule, two people at once. Most lasting rules belong here | On the engine with Hub's libs, controls, table services and routes, and PostgreSQL |
| Script | JavaScript that works without a page, or a build tool | With Node's own test runner |

A page check is temporary: make it with `verify` while building, and keep the rule behind it as a server test.

A test calls the endpoint, as the page does:

```cfml
<!--- An order that was once sent can't be deleted. --->
<cfscript>
    buyer = one("INSERT INTO moo_profile (full_name, email, app_name, can_login) VALUES ('Test Buyer', 'buyer@example.com', 'hub', true) RETURNING id::text AS id").id;
    order = callEndpoint("/orders/", "save", buyer, { "reference": "A-1" }).id;
    callEndpoint("/orders/?id=#order#", "send", buyer);
    callEndpoint("/orders/?id=#order#", "recall", buyer);

    expectRefusal("it isn't deleted", "was sent before", function() {
        callEndpoint("/orders/?id=#order#", "delete", buyer);
    });
    expectEqual("and is still there", count("SELECT count(*) FROM orders"), 1);
</cfscript>
```

Test a library function directly when several routes, an app or a job share its rule. Never make one, or make a private one public,
for a test: [where logic goes](conventions.md#where-logic-goes).

Each file starts on an empty copy of the project's schema, with an engine process, variables and helpers of its own.
Nothing passes from one file to another, so the order never matters. Make all the data a file needs in the file, and
keep it synthetic. The `config/verification.json` fixture isn't loaded.

Prove a new test can fail for the right reason before keeping it.

## What a server test can call

`lib` is `application.lib`. A file's plain variables are seen by the functions it declares.

| Function | What it does |
| --- | --- |
| `expectEqual(label, found, expected)` | Compares numbers by value, and text, arrays and structs exactly, letter case included. Text such as `0012` is a code, not a number |
| `expectRefusal(label, words, call)` | The call must fail with a message that has these words. The words are required, so an unrelated error doesn't pass |
| `callEndpoint(address, endpoint, as, data)` | Calls a Hub endpoint and answers what the page would get. [More below](#calling-an-endpoint) |
| `mayUse(address, endpoint, as)` | Whether Moopa's access check lets this person use the endpoint. It doesn't run it |
| `check(label, ok, found)` | For anything else. `found` is printed when `ok` is false |
| `refusal(call)` | Why a call was refused, or an empty string |
| `one(sql, values)` | The first row. Each `?` takes the next value, as text |
| `count(sql, values)` | A number: `count("SELECT count(*) FROM orders")` |
| `together(n, work)` | Runs `work(n)` in that many threads that start at the same moment, and answers what each returned, or `{ error }` |

### Calling an endpoint

```cfml
line = callEndpoint("/orders/#order#/lines/?id=#line#", "save", buyer, { "quantity": 2 });
check("an outsider can't", !mayUse("/orders/", "delete", outsider));
```

- `address` is the page's own, with the ids in its path and any `?id=`. `data` is what the page sends as `body`.
- `as` is the profile id of who is signed in, or `""` for nobody. Add `sysadmin = true` for a sysadmin.
- The answer is what `req()` gives the page: JSON is already read, so a date is text.
- An endpoint that refuses, with `core.refuse()` or any status from 400, throws its message. Use `expectRefusal`, or `refusal` for
  the message. An endpoint that fails with an error is never a refusal: it ends the file and says where.
- `callEndpoint` doesn't check access, so a test of what an endpoint does needs no roles. Test access on its own with `mayUse`, and only
  where a mistake would matter. An endpoint that answers different people differently is tested by calling it as each of them.
- Each call has a `request` and `url` of its own, as a new request does. Afterwards the file's own are back.
- One call at a time, so not inside `together`. For a race, let the test's SQL be the other side.
- It is for endpoints that return data. An endpoint that redirects, sends a file or aborts ends the test, and menus aren't loaded, so
  look at a page with [`verify`](verification-cli.md).

The first call in a file loads Hub's routes, which takes about a third of a second. Other apps' routes aren't there.

For a race, make each side wait for what it depends on, such as a lock, and avoid fixed pauses. A run can't finish before
its slowest file, and the runner names any that takes over 6 seconds.

## `--changed`

It compares the branch, uncommitted and new files included, with where it left `origin`'s default branch (`--base` names
another). `tests/features.json` says which code affects which feature:

```json
{
  "features": {
    "orders": ["code/apps/hub/routes/orders/**", "code/shared/lib/orders.cfc"]
  },
  "affects_nothing": ["docs/**", "*.md"]
}
```

`*` stays inside one folder and `**` crosses folders. A changed path that nothing here names runs everything, and so does
every change while there is no such file. So list a path only when you know every feature it affects, under each of them.
Leave out code that much of the project uses. A change inside `tests/<feature>` runs that feature.

## Results

Each failure gives the check, what was expected and what was found. The exit code is 1 when a check fails, a file crashes,
hangs (`--timeout`, 60 seconds), stops early, has no checks or skips one, or when no test is found. It is 0 when `--changed`
finds that nothing is affected. A code file in a feature's folder that isn't named as a test stops the
command, as it would never have run. Name a folder that holds something else under `other_folders` in `tests/features.json`:
`"other_folders": ["load-tools"]`. A file and line in a crash come from the engine, which can name the last function called instead.

`--jobs` sets how many files run at once. The default is three quarters of the processors, or fewer when memory is short.
`--random [seed]` shuffles them. Otherwise the slowest go first.

## What it runs, and its limits

- Each run starts its own PostgreSQL in memory on a Docker network with no published ports and no way out. It never reads
  the project's `.env`, and refuses a tree with an environment file inside `code/` or `tests/`. Server tests refuse any
  database this command didn't start.
- `database_image` comes from [`config/verification.json`](verification-cli.md#the-projects-settings). The engine is the image
  the project's `Dockerfile` builds on, so tools that the Dockerfile adds aren't there.
- The project's `Application.cfc` doesn't run, so its settings and `app_hooks` aren't there either.
- The schema is made from the table definitions. The database server is then saved with it in `~/.cache/moopa-tests` for the
  next run: about 70 MB each, and the last five are kept. Every run also compares the saved schema with the definitions, and
  starts over when they differ.
- The engine processes of a run share one container, and so its `/tmp`. Give a file you write there a name of its own.
- Runs don't wait for each other or for `verify`. Each removes what it made. After a crash the next run does, by a lock the
  dead run no longer holds.
- Script tests are given `PATH`, `HOME`, `LANG` and `TMPDIR` and no other variables.

`python3 scripts/test_run_tests.py`, from Moopa's root, checks these promises against a small sample project.
