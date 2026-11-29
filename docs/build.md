# The build

A **build** is what a running app is made of:

- **the project's commit:** the hosting passes it as `BUILD_COMMIT`, with the repository as `BUILD_REPO` (`owner/name`)
  for its address;
- **the Moopa commit:** `code/moopa-commit.txt`, which the project's `npm run moopa -- sync` writes from `code/moopa`;
- **the engine's version:** RustCFML's own, which it reports as Lucee `7.<version>` (`server.lucee.version`);
- **when it started:** the first time this server started an app, in UTC.

`application.lib.build.current()` returns it:

```json
{
  "project": { "repository": "owner/name", "commit": "4f2c…" },
  "moopa": { "commit": "0442c1e…" },
  "engine": "0.751.0",
  "started_at": "2026-11-29T02:10:00Z",
  "local": false
}
```

A commit that isn't known is an empty string. A local run has no `BUILD_COMMIT`, so its project commit is empty and
`local` is true. A project without `code/moopa-commit.txt` reports no Moopa commit.

## Where it shows

- **System → App Summary**, for a sysadmin, shows it at the top, and its JSON (`?X-Endpoint=load`) carries it as
  `build`.
- **`/sysadmin/build/`** answers it as JSON to a request carrying the project's `BEARER_TOKEN`
  (`Authorization: Bearer …`, docs/route-access.md), for an agent or a script: after a merge, check the build shows
  the merged commit before saying it's live.

Neither is public: a build names the exact code and engine an app runs.

## Keeping the Moopa commit in step

The image has no git, so the app can't ask `code/moopa` which commit it is. `npm run moopa -- sync` writes it into
`code/moopa-commit.txt`, and `scripts/assert-moopa-commit.py`, which the project's `moopa-checks` run, fails a change
whose file doesn't match `code/moopa`. Moving Moopa is: check out the new commit in `code/moopa`, run the sync, and
commit both.
