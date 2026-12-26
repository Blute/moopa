# The Schema page

System → Schema (`/sysadmin/schema/`, Hub only) lists the SQL that would bring the database in line with the table definitions. Moopa never runs it: a sysadmin selects statements, reviews them and copies the script.

The statements come from Moopa's own library, `application.lib.schemaSync.compareDatabaseSchema(application.lib.db.codeSchema)` (`lib/schemaSync.cfc`). It reads the database's catalogue and builds SQL text; it never changes the database. It returns an array of structs, in the order they must run:

| Key | Required | Meaning |
|---|---|---|
| `table_name` | yes | The table the statement changes |
| `priority` | yes | Run order; the array is already sorted by it |
| `title` | yes | A short label, such as `DROP COLUMN: orders.notes` |
| `statement` | yes | The SQL, without a trailing semicolon or with one |
| `destructive` | yes | `true` or `false`; see below |
| `mismatches` | no | `[{ param, db, code }]`, shown as a diff when the definition and the database disagree |

## Without signing in: `?deploy`

An operator can read the same statements without a sysadmin sign-in, such as straight after a deploy that changed the table definitions, by opening the Hub with the deploy key:

```
https://hub.example.com/?deploy=<DEPLOY_KEY>
```

The answer is plain text: each statement ended with a semicolon and a blank line, in the order they must run, or `NOTHING TO DEPLOY`. Like the page, it never changes the database. It needs `DEPLOY_KEY` set in the Hub's environment and matched exactly; a wrong key, or none set, is an ordinary request. Another app answers it with a 404.

A running Hub answers it as it is. So does the request that starts the Hub (the first after a deploy or `?init`): it works the statements out as soon as the libraries are loaded, before anything reads a table the database may not have yet, and answers once starting ends. When starting fails, because the database is behind or for any other reason, the statements still come back, in place of Moopa's error page, so a Hub that can't start can still say what it needs. That answer is a 500, and the engine adds its own note of the failure after the statements. The preview itself logs nothing.

The key travels in the query string, which lands in access logs, so it only grants this read-only preview. Pass it to curl from a config on standard input rather than on the command line.

## Destructive statements

A statement is **destructive** when it drops a column the table definitions no longer declare, losing the data in it. Nothing else is: dropping an index, a foreign key or a default, and retyping a column, are not, and neither is dropping a generated column that the same script adds back to change its expression.

The page hides destructive statements until the sysadmin turns on **Show destructive**, and hiding them again clears them from the selection, so the script that is copied never drops a column nobody saw. On a database several branches share, the definitions on one branch do not declare the columns another branch has added, so they show here as drops: they stay out of the way unless asked for.

The page refuses to render when a statement has no boolean `destructive`, naming the statement, rather than guessing which statements are safe.

## Field CHECK review

For existing columns, Schema reports missing or changed simple integer bounds
(non-negative integer comparisons joined by AND, or BETWEEN) and IN lists of two
or more simple quoted words (letters, digits, underscores and hyphens). It recognises
PostgreSQL's equivalent range and array forms. It also flags multiple, unvalidated
or unenforced checks for these declarations. A single-column database check with
no field declaration is a review item, even when managed outside Moopa.

Review items appear on the page and in the deploy preview as priority-zero SQL
comments. Inspect the field and the database constraint before deciding whether to
change either. Moopa never generates replacement or removal SQL for these checks.
A comment remains until the discrepancy is resolved. Disposable startup requires a
clean second preview, so review any outstanding comments there too.

This comparison does not cover arbitrary expressions, multi-column constraints or
checks on domains. A clean preview does not establish equivalence for those cases.
New tables and columns still include the declared check in the initial SQL.

## Comparing expressions

A column default or a generated column's expression is compared after both sides go through `normalizeExpression()`: Postgres stores an expression rewritten (casts and parentheses added, a function or column named by a keyword double-quoted, so `left(...)` comes back as `"left"(...)`, and `TRIM(x)` as `TRIM(BOTH FROM x)`), so casts, parentheses, double quotes and whitespace are removed from both, and `TRIM(BOTH FROM` reads as `TRIM(`. A generated column whose expression still differs is dropped and added back, because Postgres cannot alter one in place. An expression the page keeps proposing after it has been run is a difference this normalising misses: fix it here, with a check in `scripts/schema_sync_test/run.cfm`.

## Upgrading an existing app

`schemaSync` used to be each project's own Hub library (`code/apps/hub/lib/schemaSync.cfc`). It is Moopa's now, so **delete the project's copy** when moving to this Moopa: two libraries of one name stop the app starting (`Duplicate library 'schemaSync'`). Nothing that calls `application.lib.schemaSync` changes.

## Constraint-owned indexes and review notices

PostgreSQL owns the indexes backing primary, unique and exclusion constraints. Schema
leaves them alone. A foreign key can also reference an ordinary unique index. Schema
still compares that index, but refuses to drop it while the reference exists.

When a declared index name collides with a constraint-owned index, or rebuilding a
generated column would affect a constraint, review the dependency first. The page and
deploy preview show a priority-zero SQL comment and withhold statements for that table.
Resolve the conflict and preview again before using the rest of the script. A review
comment applies no changes. Changing the framework requires no database migration.
