---
name: assets-management
description: Trace Moopa file uploads, signed asset URLs, transformations, downloads and cache or access failures.
---

# Asset delivery

Start with `code/moopa/docs/object-storage.md` for the storage backend, upload
flow, Worker bindings and upgrade steps. Use `moopa-components` for upload UI.
Distinguish an application record's permissions from access granted by an already
issued link. Check the caller's access before signing. Keep private uploads
private unless publication was explicitly requested.

## Trace a signed request

1. Confirm the file record and storage path in synthetic data. A file ID,
   an object key and a delivery URL have different purposes.
2. For lists, sign in the query. For example,
   `signed_asset_url(moo_file.path, 'EOD', 'i', 'width=100')`.
   For one path in memory use `application.lib.cloudflare.signed_asset_url`.
   Both use the PostgreSQL implementation in `code/moopa/config/init/cloudflare.sql`.
   Choose a lifetime appropriate to the access granted. Treat signed URLs as secrets.
3. Match the path to `code/moopa/config/init/cloudflare-signed-assets-worker.js`.
   Raw bytes use `/a/`, image transforms `/i/`, PDF Markdown `/m/`, rendered PDF
   pages `/p/` and video redirects `/v/`. Check the required bindings for that
   path and the configured origin. Changing parameters after signing can invalidate a URL.
4. For a refusal check expiry, clock, signing configuration and whether the SQL
   and Worker support the same operation. For a missing object check the key and
   origin. For stale or transformed output check response type, validators,
   range handling and cache behaviour with a synthetic file.

Never print credentials or signed links. Use the operator's approved configuration
paths. Treat hosted SQL and Worker deployment as separate operations requiring
the applicable approvals. For Worker changes run `node scripts/test_assets_worker.mjs`
from the framework checkout.
