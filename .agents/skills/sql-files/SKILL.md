---
name: sql-files
description: Organise Moopa project SQL scripts, distinguish initialisation, functions, one-off changes and disposable fixtures, and document safe execution.
---

# Project SQL files

Use the project's `config/sql/` tree. Check its existing naming and deployment
procedure first. Table definitions and schema previews are covered by
`moopa-table-definitions` and `code/moopa/docs/schema.md`.

| Purpose | Convention |
| --- | --- |
| Fresh database prerequisites | Keep the existing `moopa_init.sql` or project bootstrap entry. Make repeated initialisation safe. |
| Reusable functions | `func_<name>.sql` with compatible, repeatable definitions. Document prerequisites and adoption steps. |
| One-time migration | `run-once-<purpose>.sql`. Record the target, preconditions, expected effect, verification and where it has run. Follow project retention rules after rollout. |
| Recurring manual task | Where the project uses `task-`, document who runs it, when and whether repeating it is safe. |
| Synthetic data | Keep fixtures separate from deployment scripts, for example in `verification/`. Guard against use outside an isolated verification run. |

A filename never grants permission to execute a script. Production changes are
additive only. Never run SQL against a hosted database without the user's
approval for that exact SQL. Keep secrets and real records out of scripts and
examples. For local synthetic checks see `code/moopa/docs/verification-cli.md`: `verify`
loads the project's fixture with `moopa.disposable` on, which the fixture should insist on.
