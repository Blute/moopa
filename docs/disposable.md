# Disposable Hub verification

Use this opt-in helper when an operator permits a temporary PostgreSQL container for
synthetic checks. It starts a committed project snapshot with its pinned Moopa
revision. Uncommitted edits are excluded. Ordinary development keeps its existing
database and workflow.

To check edits as you make them, use [`verify`](verification-cli.md) instead. This helper
is for a committed revision in the engine's production mode, and for first-run setup.

Run from the project root with Python 3.12+, Git, a local Docker engine and a
trusted checkout with its submodule initialised. Have both images available
locally. Supply the final Hub image built from the project's Dockerfile for
the revision under test, including curl and any project-specific packages.
Rebuild it when the runtime changes. The helper mounts the snapshot over
/var/www/code, as in development. Use an image free of embedded credentials.
Choose a PostgreSQL 18 image with the extensions the project's initialisation
SQL needs. The helper never pulls an image.

```sh
python3 code/moopa/scripts/disposable.py up sample \
  --database-image example-postgres:18 --hub-image example-hub:local
```

If Docker has exhausted its network pool, supply an unused private CIDR with
`--subnet`. Use a distinct name for each run. The output identifies both commits.
The helper mounts a read-only Git archive, generates credentials, creates a
temporary data directory in memory and connects the two containers to one
internal network. It publishes no ports. Requests use curl on loopback inside
Hub. No host .env, hosted database, email delivery or browser gateway is needed.
Use trusted code and images only. Docker administrators can inspect containers,
including their temporary credentials. Keep logs and cookie files private.

The initial SQL comes from the project and Moopa, followed by the Hub schema
preview. When the starter's first-run gate is present the preview uses the
setup path. If startup reads missing tables, the initial preview can arrive
with HTTP 500. The helper recognises the RustCFML HTML error suffix after
the final SQL separator and applies only the preceding schema. Other error
formats fail closed. The second preview must return HTTP 200.
This creates the schema only. It does not run onboarding or load
business data. Hub restarts and must report a clean second preview.

## Verify first-run onboarding

For a new project that still has the setup gate, use a fresh run name and the same local images:

```sh
python3 code/moopa/scripts/disposable.py first-run onboarding \
  --database-image example-postgres:18 --hub-image example-hub:local
```

This mode leaves the temporary database empty for Hub's own setup form. It checks the initial
redirect, submits setup, checks anonymous access, signs in as the synthetic administrator and
opens Hub and System → Theme. It compares the icon stylesheet links to the committed
`moopa.json` and checks that the schema preview is clean. For bundled Free it also fetches the local CSS
and compares it with the pinned files, allowing anonymous paths to rewrite font URLs. Use `up` for a finalised project.
Both modes leave the run available for inspection. Neither uses a running application URL.

This exercises development HTTP inside the container. To check delivery of a restricted kit,
use a browser on an authorised target hostname. Verify the stylesheet, font and a known
kit-only glyph after adding a hostname or changing the kit. Keep this external check out of CI.

## Exercise the application

Keep the scenario and synthetic data in the project. This example assumes
the project provides a SQL fixture and an authenticated orders route.

```sh
PYTHONPATH=code/moopa/scripts python3 - <<'PY'
from pathlib import Path
from disposable import Run, Session

run = Run("sample")
run.sql(Path("fixtures/orders.sql").read_text())
buyer = Session(run).login("buyer@example.com")
other = Session(run).login("other@example.com")
for session, expected in [(buyer, {"A"}), (other, {"B"})]:
    status, data = session.endpoint("/orders/", "load", {"page": 1})
    assert status == 200
    assert [row["reference"] for row in data["records"]] == sorted(expected)
PY
```

Each session has its own cookie jar. Run related scenarios in one Python process
so you can reuse a signed-in session for the same actor and avoid sign-in throttling.
Use separate sessions for different actors or when testing independent logins.
Sign-in uses the development email link
and the application's approval and continue actions. A fresh GET of the
sign-in page must then redirect the signed-in browser. Verify the user's
permissions separately through a protected result. Check
both allowed and excluded records. Use `request("/orders/")` for a page or
`endpoint` for JSON. Both return status and body, without following redirects.
`request` preserves the exact response bytes, including line endings and
surrounding whitespace. Decode explicitly for text. `endpoint` parses JSON
and falls back to the original bytes for other responses.
Use synthetic example.com accounts only. The generated setup account is
admin@example.com. Keep regular checks on ordinary users.

## Inspect and remove

```sh
python3 code/moopa/scripts/disposable.py down sample
python3 code/moopa/scripts/disposable.py down sample --remove
```

The first command checks ownership and reports what would be removed. The
second removes those containers, their network and the private snapshot under
`~/.local/share/moopa-verification/sample`. Follow the operator's cleanup rules.
Stopping the database loses its data. After a failed start, try the dry run
before removing anything. If ownership checks fail, inspect Docker and the
recorded IDs manually. Never substitute another database or prune shared resources.
