# Object storage (S3 and R2)

Moopa talks to S3-compatible stores, AWS S3 and Cloudflare R2, through its own client, `application.lib.s3_client`. It signs requests itself (`aws_sigv4`) with static keys or the ECS task role (`aws_credentials`), so no Lucee S3 extension is needed.

## The default store

Moopa's uploads (`moo_file` through `file_upload`, and `moo_video`) use the application's default store, `s3_client.defaultStore()`:

- **Bucket:** the `S3_BUCKET` environment variable.
- **Endpoint, region and keys:** the application's S3 settings in `Application.cfc`, in Lucee's own names:

```cfml
this.s3 = {
    host: server.system.environment.S3_HOST,                 // https://<account>.r2.cloudflarestorage.com, or s3.<region>.amazonaws.com
    defaultLocation: server.system.environment.S3_REGION,    // the signing region; R2 signs as "auto"
    accessKeyId: server.system.environment.S3_ACCESSKEYID,
    awsSecretKey: server.system.environment.S3_AWSSECRETKEY
};
```

Leave both keys empty to sign with the ECS task role (AWS S3 only; R2 needs keys). A missing bucket, endpoint or region throws `s3.config.missing` naming the variable or `this.s3` key to set.

## Upgrading an existing app

Before this, Moopa's uploads went through the Lucee S3 extension (`s3generatePresignedUrl`), which read only `this.s3.host`, `accessKeyId` and `awsSecretKey`. Moopa now signs the request itself, and SigV4 signing needs the region too. So when an existing app moves to this version of Moopa:

1. **Add `defaultLocation` to `this.s3`** in `Application.cfc`: the store's signing region, `"auto"` for Cloudflare R2, the bucket's region (e.g. `"ap-southeast-2"`) for AWS S3. Without it, every `moo_file` and `moo_video` upload fails with `s3.config.missing: … set this.s3.defaultLocation in Application.cfc …`.
2. **Use `defaultLocation`, not a key of your own** such as `region`: Lucee rewrites `this.s3` into its fixed set of keys (`host`, `defaultLocation`, `accessKeyId`, `awsSecretKey`) and drops any other.
3. **Rename any libs of your own called `s3_client`, `aws_sigv4` or `aws_credentials`**: Moopa refuses two libs with one name, so the app would fail to start.
4. **Keep or drop the S3 extension as your own code needs.** Moopa no longer uses it. If the app still calls `s3write()`, `s3readBinary()`, `s3generatePresignedUrl()` or reads `s3://` paths itself, keep the extension installed until those calls move to `s3_client`. Once nothing calls them, remove it from the image.

## Using the client

Every call takes a store: `defaultStore()`, or one built with `configure(label, bucket, region, endpoint, accessKeyId, secretAccessKey)` for another bucket.

| Call | Does |
|---|---|
| `readObject(store, objectKey)` | the object as text |
| `readObjectBinary(store, objectKey)` | the object as bytes, in memory |
| `downloadObject(store, objectKey, filePath)` | streams the object to a file, for anything large |
| `writeObject(store, objectKey, value, contentType)` | writes text or bytes |
| `objectExists(store, objectKey)` | asks the store (HEAD): true, false, or throws |
| `headObject(store, objectKey)` | what the store holds (HEAD): `{ exists, size, contentType, etag, metadata }` (etag without quotes, user metadata by name) |
| `readObjectStart(store, objectKey, bytes)` | the first `bytes` bytes (a ranged GET), to read a file's signature |
| `copyObject(store, sourceKey, targetKey, metadata)` | copies it to another key inside the store (one CopyObject, up to 5 GB), keeping its Content-Type, with `metadata` (optional) in place of the source's; returns the copy's ETag |
| `deleteObject(store, objectKey)` | deletes it |
| `listObjects(store, prefix)` | `[{ key, etag, size, last_modified }]` under a prefix |
| `presignedUrl(store, objectKey, method, expiresSeconds, signedHeaders)` | a URL a browser can GET or PUT without credentials; with `signedHeaders` (such as `{ "Content-Type": "image/jpeg", "Content-Length": 48213 }`) the browser must send each with exactly that value, or the store refuses it |

A failed request throws `s3.request.failed` with the store's status and answer in the detail.

## Engines

The client is plain CFML: no Java classes and no XPath, so it runs the same on Lucee and on RustCFML (verified against AWS's SigV4 and presigned-URL examples and live against R2, on RustCFML 0.653.14 and 0.751.0).

Three RustCFML notes:

- **Binary writes need 0.751.0 or later** (the version checked). Earlier engines send a binary `cfhttp` body as the text `<Binary>` ([RustCFML#490](https://github.com/RustCFML/RustCFML/pull/490)), so `writeObject` with bytes fails there (`XAmzContentSHA256Mismatch`). Text writes, reads, downloads, presigned URLs and Moopa's own uploads (which only presign) are unaffected.
- **A HEAD asks for an uncompressed answer** (`Accept-Encoding: identity`). On RustCFML 0.751.0 `cfhttp` fails with `reading the response body failed: unexpected end of file` when a HEAD's answer says it is compressed, which R2 does for an object that isn't there. Without the header `objectExists()` and `headObject()` threw for a missing object instead of answering, and so `file_upload.finish()` threw instead of answering `not_uploaded`.
- **`defaultStore()` uses the `this.s3` read at application start**, not `getApplicationSettings()` at each call. On RustCFML 0.751.0 `getApplicationSettings()` inside a `cfthread` has none of the application's own keys, `s3` among them, so a store asked for in a thread (a background job writing a file) threw `s3.config.missing`. A change to `this.s3` takes a re-initialise.

```cfml
store = application.lib.s3_client.defaultStore();
application.lib.s3_client.writeObject(store, "reports/#id#.pdf", pdfBytes, "application/pdf");
uploadUrl = application.lib.s3_client.presignedUrl(store, "uploads/#name#", "PUT", 300);
```

## Uploads from the browser

A browser uploads a file straight to the store through `application.lib.file_upload`, which checks it at both ends. Never hand a browser a bare `presignedUrl` for PUT: it lets it store any body of any length and type under your key.

1. **Start** (`start(file_name, file_size, owner, kinds, max_bytes)`): refuses a file of a kind the caller doesn't accept, an empty one or one over `max_bytes` (`{ success: false, error_code, error }`, with `error_code` `file_type`, `empty` or `file_size`). Otherwise it makes the `moo_file`, records the upload under way (`moo_file_upload`), and returns `{ success: true, file, presignedURL, headers }`. The URL is signed for the file's Content-Type, chosen by the server from its extension, and its exact Content-Length, so the store refuses any other body.
2. **PUT**: the browser sends the file to `presignedURL` with exactly `headers`. Its Content-Length is the browser's own, from the file.
3. **Finish** (`finish(file_id, owner)`): checks the store holds the file at its signed size and type, and that its first bytes are a file of its kind (a page named `.jpg` is not an image). Returns `{ success: true, file }`, with an image's thumbnail now its own picture. A file that never arrived, or isn't what its name says, is removed: `{ success: false, error_code }`, `not_uploaded` or `file_content`.

`kinds` is a list of `image` (JPEG, PNG, GIF, WebP, HEIC/HEIF, TIFF, BMP), `pdf`, `video` (MP4, M4V, MOV, WebM, Matroska, AVI), `zip`, `office` (DOCX, XLSX, PPTX) and `drawing` (STEP, DWG, DXF). SVG is no kind: it is a document that can run script. Nor are the older `.doc`, `.xls` and `.ppt`, the usual carrier of macros. An office file or a drawing is never opened in the browser: the signed assets Worker serves it as a download.

**An endpoint that only uploads** answers with `answer(data, owner, kinds, max_bytes)`: `finish()` when the request names a `file_id`, `start()` otherwise, and a refusal as a 422 marked `X-Refusal`, which `req()` shows. An endpoint that does more, such as attaching the file to a record or capping how many a record holds, calls `start()` and `finish()` itself.

**The owner** is whatever the caller vouches the upload belongs to: `"moo_profile:" & session.auth.profile.id` for a signed-in person, or a record an anonymous visitor owns, checked by the route first. Only an ask naming the same owner may finish or `discard()` the upload, so one visitor can't finish another's. `underWay(owner)` counts the owner's uploads still under way, for a caller that caps how many files an owner holds.

**Abandoned uploads**: a browser that starts an upload and never finishes it leaves a file and maybe an object. `sweep()` removes every upload left unfinished for a day. Run it on a schedule.

### Videos

A video for Cloudflare Stream uploads the same way through `application.lib.video_upload`, onto a `moo_video` instead of a `moo_file`:

1. **Start** (`start(file_name, file_size, owner, max_bytes, metadata)`): the same refusals (`file_type` for anything but a video, `empty`, `file_size`). Otherwise it makes the `moo_video` with `metadata` merged into its own (what the video is for, a length limit), records the upload (`moo_video_upload`), and returns `{ success: true, video, video_id, presignedURL, headers }`. The URL works for 30 minutes.
2. **PUT** with exactly `headers`.
3. **Finish** (`finish(video_id, owner, source)`): the same check (`file_upload.storedFault()`), and only then hands the file to Stream (`moo_video` `sendToStream()`). Returns `{ success: true, video }`. A file that fails is removed with its video, and Stream is never asked. Of two finishes at once only one copies to Stream. A copy Stream refuses throws `moo_video.streamRefused` and puts the upload back as it was, to finish again or be swept; any other failure (no answer, or one after Stream took the copy) throws and leaves the upload finished, because Stream may hold a video and asking again could bill a second one. A caller whose own record refers to the video before its upload finishes passes `release`, a function given the video id that lets go of it before the video is removed.

An endpoint answers a refusal with `refused(result)`, a 422 marked `X-Refusal` that `req()` shows. `discard(video_id, owner)` drops an upload the browser gave up on, `underWay(owner)` lists an owner's, and `sweep()` removes those left a day. A record that refers to a video before its upload finishes lets go of those `abandoned()` lists before the sweep, because the sweep deletes the `moo_video`. The `moo_video` service's `handleVideoAction()` now only polls Stream (`video_ids`) and deletes (`delete`, `video_id`).

## Serving uploaded files

The signed assets Worker (`config/init/cloudflare-signed-assets-worker.js`) answers every request `X-Content-Type-Options: nosniff`, and opens only images, video, audio and PDFs in the browser. Anything else a raw asset (`/a/`) is stored as, SVG and HTML included, is a download (`Content-Disposition: attachment`), so a signed link can never show a page on the asset hostname. `node scripts/test_assets_worker.mjs` checks it, and what `/p/` asks of the PDF service.

### Upgrading the signed assets Worker to read from S3

Existing R2 deployments need no changes. With `STORAGE_PROVIDER` omitted or set to `r2`, the Worker reads its `ASSETS_BUCKET` R2 binding as before.

To serve an existing private S3-compatible bucket, redeploy `config/init/cloudflare-signed-assets-worker.js` with these Worker settings:

| Setting | Value |
| --- | --- |
| `STORAGE_PROVIDER` | `s3` |
| `S3_BUCKET_HOST` | Bucket-qualified origin hostname, e.g. `example-bucket.s3.us-east-1.amazonaws.com`, without scheme, port or path |
| `S3_REGION` | Signing region for that origin, e.g. `us-east-1` |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Worker secrets for a dedicated read-only key scoped to this bucket |

Use the direct HTTPS endpoint with virtual-hosted addressing and Signature Version 4. The Worker sends only HEAD and GET requests, including byte ranges. It refuses redirects. It needs no listing or write permissions. An origin that hides missing files with 403 will produce a 502 upstream error. The Worker maps an explicit 404 to 404.

Keep the existing signing settings, image transformations and PDF service binding. The Worker signs each origin read privately. The browser still uses the same signed asset URLs. This setting covers all reads including published files. It neither moves objects nor changes uploads. Keep the app writing to the same bucket. There is no fallback between stores. To switch back, bind `ASSETS_BUCKET`, select `r2` and remove the S3 secrets after verifying the objects are present at the same keys.

Run `node scripts/test_assets_worker.mjs` locally. It uses in-memory fixtures for both backends and needs no credentials.

### A page of a PDF as an image

`/p/` answers one page of a stored PDF as an image, so a PDF gets a thumbnail or a page preview without anything being made or stored when it is uploaded. Sign it like any other asset, with kind `p` (or `page`):

```sql
SELECT signed_asset_url(moo_file.path, 'EOW', 'p', 'page=1&width=120&height=120&fit=cover') AS thumbnail
```

- `page` counts from 1 and is 1 when not given. A page the PDF doesn't have is a 404.
- `width`, `height`, `fit` and `quality` resize the page exactly as `/i/` resizes an image, in the newest format the browser's `Accept` header takes (AVIF, then WebP). With none of them the page comes 1600 pixels wide.
- `render=<width>` (16 to 4000) answers the page as a PNG that many pixels wide without image resizing, for a zone that doesn't have Images Transformations.
- A file that isn't a PDF is a 415, and one that can't be opened (damaged, or needing a password) a 422.

The rendering is done by a **PDF service** the signed assets Worker reaches through a service binding named `PDF_PAGES`. The Worker never reads the PDF: it checks the signature and that the file is a PDF, then gives the service an address of its own to read it from (`/a/`, signed for five minutes), so a PDF's size is bounded by the service, not by a Worker's memory. Set `MAX_PDF_PAGE_BYTES` on the Worker to refuse larger PDFs (413) before the service is asked. Without the binding `/p/` answers 500 `Missing PDF_PAGES binding`.

The service holds no files and no keys, so one of it can serve every app. Moopa does not ship one; what the Worker asks of it is:

```
POST /page   {"source": "<address the PDF can be read from>", "page": 1, "width": 400}
200  image/png, that many pixels wide
404  no such page          413  the PDF is too large          422  not a PDF that can be opened
```

Anything else it answers is a 502 to the asker. A container running a PDF library (PyMuPDF, PDFium) behind a Worker fits: it can download a large PDF to disk and read only the page.

A page is rendered each time an address is first asked for, then kept in the edge cache until the address expires, so sign with a period-aligned expiry (`EOW`, `EOM`) as for thumbnails.

## Published files

A file can also be **published**: answered at a fixed, readable address on one of the project's own sites, without a signature, such as `https://www.example.com/datasheets/product.pdf`. Use it for what a public website shows search engines and links to (datasheets, brochures, product photos), where a signed link's address on the asset hostname, with its `?exp=…&sig=…` and an id that changes with every upload, is the wrong address to rank or share. Everything not published stays private and signed.

Usually a table definition says which files are published (below, "Publishing a table's files"), and Moopa keeps them in step with their records. Underneath, and for anything else, are these calls:

```cfml
application.lib.published_files.publish("www", "/datasheets/product.pdf", moo_file.path)   // copies it to public/www/datasheets/product.pdf
application.lib.published_files.unpublish("www", "/datasheets/product.pdf")
application.lib.published_files.isPublished("www", "/datasheets/product.pdf")
application.lib.published_files.list("www", "/datasheets/")                                 // [{ address, size, last_modified }]
```

- **The bucket is the record** for these calls. `publish()` copies the stored file inside the store (`copyObject`, nothing passes through the app) to `public/<site>/<address>`, and keeps no record of its own: what is under `public/` is what is published.
- **An address never changes.** Publishing again at the same address replaces the file there, so a new version of a datasheet keeps its address, and the links and search ranking that point at it.
- **Addresses** start with `/` and are segments of letters, digits, dot, dash and underscore. Site names are lowercase letters, digits and dashes. Anything else throws `published_files.invalid`. Prefer lowercase, dash-separated addresses that say what the file is.
- **Unpublishing** removes the copy, not the original. Browsers may keep their copy for up to five minutes more. Deleting the original does not unpublish it: the published copy is the project's to remove.
- **Size:** a copy is one CopyObject, so a file over 5 GB can't be published.

### Publishing a table's files

A `many_to_many` field of `moo_file` can declare that its files are published, in its table definition:

```cfml
"is_published": { "type": "bool", "nullable": false, "default": "false" },
"datasheet": { "type": "many_to_many", "foreign_key_table": "moo_file",
    "publish": { "site": "www", "address": "/datasheets/{slug}.pdf", "when": "is_published" } },
"images": { "type": "many_to_many", "foreign_key_table": "moo_file",
    "publish": { "site": "www", "address": "/images/{slug}/{name}.{ext}", "when": "is_published" } }
```

- **`site`** is the site the files are published on, as the Worker's `PUBLIC_SITES` names it.
- **`address`** is where each file goes:
  - `{field}` is the record's value of that column, `{name}` the file's name without its extension, and `{ext}` its extension.
  - `{field}` and `{name}` are made readable: lowercase letters and digits, with dashes between. So `Front View (2).JPG` gives `front-view-2` and `jpg`.
  - The literal parts are lowercase too, so every address has one spelling.
  - It starts with a literal folder (`/datasheets/`), so its copies can always be swept (below).
  - `{name}` and `{ext}` are always the file's, even when the table has columns of those names.
  - A placeholder must be a plain column, not a link, list, `jsonb` and so on.
- **Without `{name}`**, a field publishes its first file only (in its order): one address, one file. With it, two files whose names come out the same get `-2`, `-3` before the extension, in the files' order. Removing the first shifts the numbers of the rest.
- **`when`** (optional) names a `bool` column of the table: its files are published only while it is true. Without it, they always are.
- **The table definition is checked at start.** The app stops with `moopa.publish.invalid`, naming the table and field, for:
  - a field that isn't a `many_to_many` of `moo_file`;
  - an unknown key in `publish` (a misspelt `when` would otherwise publish always);
  - a `when` that isn't a `bool` column;
  - an address no filled-in template could make: an empty, `.` or `..` segment, one over 200 characters, or a key over 1024 bytes;
  - a template without a literal folder (`/{slug}.pdf`);
  - two fields of a table publishing to the same addresses.

**What follows a record.** `db.save` and `db.delete` keep a publishing table's files in step with each record, after it is written:
- a file added, or replaced by another, is published;
- a file removed, a changed address (the slug edited), `when` turning false, or the record deleted, unpublishes;
- only what changed is copied.

This is `application.lib.published_files.syncRecord(table_name, id)`. A project calls it itself after changing a record, its files or a `moo_file` by SQL rather than `db.save`.

**One at a time, and never inside a transaction.** Every publishing operation (a record's sync, a repair, a stray's removal) runs in a short transaction of its own, read committed, holding one Postgres advisory lock. So only one runs at a time, across every instance of the app, and what it reads is what the last one committed.
- **Saves wait in turn, holding little.** On each app instance a save's sync queues behind that instance's other saves on a named lock, holding no database connection. The one at the front waits in Postgres's own queue, in turn with the other instances and with `syncAll()`, so at most one connection per instance waits. A waiting save also holds its request.
- **A save doesn't wait long.** A save's sync gives up after 5 seconds, logs a warning naming the record, and returns `deferred: 1`. The next save in that request then doesn't wait, until one gets the lock. `syncRecord(table_name, id, waitSeconds)` called directly waits the whole seconds it is given (0 to 3600; anything else throws `published_files.invalid`).
- **The wait is for the lock alone.** Once a sync has the lock, a row it has to wait for is waited for as usual; a failure there is a failure, never a deferral.
- **`syncAll()` waits longer.** It waits up to a minute for each step, and stops its run (`deferred: 1`) if the lock stays taken that long.
- **The lock is held during store calls** (each up to two minutes when the store is slow). If an app instance loses its database connection part way, the lock goes with it while its store call may still finish. What that leaves is a copy out of step with its row, which `syncAll()` repairs.
- **Failures are logged after the lock is released.**

Inside a caller's `cftransaction`, nothing is published or unpublished, since the transaction could still roll back. `syncRecord` returns `deferred: 1`, and the record follows by its next save outside a transaction, by `syncRecord` after the commit, or by `syncAll()`.

**Publishing and unpublishing are eventual.** A save returns once the record is written, whether its files followed it, were deferred, or failed. A file can stay public after its record is unpublished or deleted until the next sync that gets the lock and succeeds: the record's next save, or `syncAll()` on its schedule. Browsers and the edge may also keep a copy for up to five minutes after it is gone.

So don't rely on unpublishing to withdraw a file at once. If that matters, check the record where the file is served, with a cache policy to match. Or call `syncRecord` after the save and act on both `deferred` and `failed`. Pages see an address stop being linked once the sync that unlinked it has committed.

**One moment's state.** Outside a caller's transaction, `db.save` writes a publishing table's record and its files in one transaction. A sync reads the record and all its publishing files in one statement, so it never pairs one save's `when` with another's files.

**Each address goes through its row in `moo_published_file`, whose `path` is its state:**
- **Publishing:** claim the row, with an empty path, then copy, then set the path and the copy's `etag`.
- **Unpublishing:** empty the path (pages stop linking it), delete the copy, then the row.

Each address has its own savepoint, moved on past its claim or its unlink. So a failure part way, in the store or in a statement, undoes only what came after; the record's other addresses go on. What it leaves is at most:
- a row with an empty path, which the next sync finishes;
- a copy without a row, which the sweep removes;
- a row without its copy, which the sweep repairs.

**Failures.** A failure is logged (`core.logError`, or the engine's log if even that fails) and counted, never thrown at the save or delete. `syncRecord` returns `{ published, unpublished, kept, taken, skipped, failed, deferred }`: `skipped` counts files no address could be made for (a value that comes out empty).

**Every copy is marked.** A copy a publishing field makes carries user metadata `moopa-published`. Its `Content-Type` is the stored file's; other HTTP metadata of the stored file (`Cache-Control`, `Content-Disposition`) is not carried, and Moopa's uploads set none.

**`syncAll()`** is the repair job. Run it once when a table first publishes (that publishes its existing records), and on a schedule. In order:
1. It unpublishes what a deleted record, or a field or table that no longer publishes, left behind. A record waiting for one of those addresses gets it in the same run.
2. It syncs every record that publishes, or has published, something. A record that fails is logged and counted, and the rest go on.
3. It compares the store with the rows, under each publishing field's literal prefix (`/datasheets/` for `/datasheets/{slug}.pdf`, `/docs/product-` for `/docs/product-{slug}.pdf`):
   - a copy that is missing, or isn't the one recorded (its `etag`), is published again;
   - a marked copy that no row accounts for is deleted.

   Each repair and each removal is decided again under the lock. A record that published or unpublished the address since the sweep listed it is left as it now is, and a copy already put right is left alone.

It returns the totals plus `repaired` and `removed`. Inside a transaction it does nothing (`deferred: 1`).

**Before moving a field's folder** (changing `/datasheets/` to `/sheets/`, say), run `syncAll()` once more on the old setting: the sweep only covers the prefixes of the current settings, so a marked copy left without a row under the old one would stay.

**Only marked copies are ever deleted by the sweep.** A file published by hand (`publish()`, which refuses to copy from a published copy, so it never carries the mark) is never touched, even under a publishing prefix. Still, don't publish by hand under a publishing field's prefix: a declared field publishing the same address replaces it.

**One database per bucket.** Two environments with their own databases (a stage and production) need their own buckets, or publishing settings with prefixes that never meet: the sweep removes a marked copy that its own database has no row for, whichever environment made it.

**`moo_published_file`** records what is published where: one row per address, with its `site`, `address` and `object_key`, the `table_name`, `record_id` and `field` that publish it, the `moo_file_id`, the `path` it was copied from, and its `etag`. Pages link a file at its own address once the row's path is set, and by its signed link until then:

```sql
SELECT COALESCE(published.address, signed_asset_url(moo_file.path, 'NEVER', 'a')) AS url
FROM product_datasheet
JOIN moo_file ON moo_file.id = product_datasheet.foreign_id
LEFT JOIN moo_published_file AS published
  ON published.table_name = 'product' AND published.record_id = product_datasheet.primary_id
 AND published.field = 'datasheet' AND published.moo_file_id = moo_file.id
 AND published.site = 'www' AND published.path <> ''
```

- **Only for projects that publish.** A project gets `moo_published_file` (a schema sync adds it) only when one of its fields declares `publish`. Without one there is no table, and `db.save` and `db.delete` work exactly as before. Until the table is in the database, publishing does nothing (the schema not synced yet).
- **An address belongs to the first record that publishes it.** Another record wanting it is counted as `taken` and left alone, until the first lets go of it.

### How a published file is answered

The signed assets Worker answers published files when its **`PUBLIC_SITES`** setting names the site's hostname, as JSON: `{"www.example.com": "www"}` answers `https://www.example.com/<address>` from `public/www/<address>`. The Worker is routed on that hostname for the prefixes the site publishes under (`www.example.com/datasheets/*`, `www.example.com/images/*`); every other address on the site goes to the app as before.

- A hostname in `PUBLIC_SITES` **only ever answers published files**, from its own site's `public/<site>/` prefix: no signed asset, no other site's file and no other key can be reached through it. The asset hostname still wants a signature for everything, `public/` keys included.
- **Only images, video, audio and PDFs open in the browser.** Anything else is a download typed `application/octet-stream`, so a published file can never show a page on the site, nor be loaded there as a script or a style. Every answer is `nosniff`.
- **Each file has one address:** a path with any percent-encoding is a 404, since an address never needs it.
- **Caching:** an answer carries an `ETag` and `Cache-Control: public, max-age=300`, so a replaced file shows within five minutes. `If-None-Match` (a list, or `*`) is answered 304 before any range. A range is served only when its `If-Range`, if any, names the current version; otherwise the whole file is the answer, so a resumed download never mixes two versions of a replaced file. Unresized files are read from the configured bucket on each request; browsers keep them five minutes.
- **An image is resized** with `?width=`, from a fixed set of widths only (160, 320, 480, 640, 800, 1024, 1200, 1600, 2000), and only when the stored file is a raster image (JPEG, PNG, WebP, GIF, AVIF). Any other width is a 400; another type a 415; an address with nothing published a 404, all without asking the resizer. A resize answer carries an `ETag` for its version and width and is kept as above; an answer Cloudflare didn't resize (see below) is `no-store` with no `ETag`, so it is asked for again each time. The resizer reads the original at one address per version of the file, and each width is kept at the edge per address, width and version, so a replaced image shows at once and an unchanged one is resized once. A failed resize is a 502 that nothing keeps.
- **Resizing needs Images Transformations on the site's zone** (and the asset hostname allowed as a source when it is in another zone). Without them Cloudflare answers the original: it is served, but never kept at the edge as a resized copy (the Worker keeps only answers marked `Cf-Resized`), and a file replaced while it was being resized is never kept under the version looked up. One edge remains: Cloudflare's own transformation cache may keep such a replacement under the replaced version's source address, which only shows if that exact earlier file is published again at the same address.
- **`ASSETS_ORIGIN`** is the Worker's own hostname (`https://<the asset hostname>`), where the resizer reads the original: a request to the site's hostname would go to the site's app, not back to the Worker. Without it, or set to a published site's hostname, a resize answers 500.
- **A `PUBLIC_SITES` that can't be read** (not JSON, not an object, a bad site name) leaves signed requests answered as ever and answers every other request 500, naming the problem. Its hostnames match in any case.
- Without `PUBLIC_SITES` nothing is published, and the Worker answers exactly as it did before published files.

### Upgrading to published files

Nothing changes for a project that doesn't publish: without a `publish` setting there is no table and `db.save` is as before, the library runs only when a project calls it, and the Worker publishes nothing until `PUBLIC_SITES` is set. A project that publishes:

1. **Redeploy the signed assets Worker** from `config/init/cloudflare-signed-assets-worker.js`, with `PUBLIC_SITES` and `ASSETS_ORIGIN`.
2. **Turn on Images Transformations** on the site's zone if images are resized (above).
3. **Route the Worker on the site's hostname** for each prefix it publishes under (a Workers route, `www.example.com/datasheets/*`). The hostname must be proxied by Cloudflare in the same account as the Worker.
4. **Check the bucket has nothing under `public/`** that wasn't published on purpose: once the Worker publishes a site, everything under `public/<site>/` is answered.
5. **Publish**: declare `publish` on the file fields (then sync the schema, which adds `moo_published_file`, and run `published_files.syncAll()` once and on a schedule), or call `published_files.publish()` from the project's code, outside any publishing field's folder. Link to the site's own addresses.

### Upgrading to PDF pages

1. **Run `config/init/cloudflare.sql` again**: `signed_asset_url()` learns kind `p`. Until then it signs a `p` as a raw asset (`/a/`).
2. **Deploy a PDF service** that answers as above.
3. **Redeploy the signed assets Worker** from `config/init/cloudflare-signed-assets-worker.js`, with the `PDF_PAGES` service binding.

## Upgrading to checked uploads

`moo_file`'s `uploadFileToServerWithProgress()` is gone: it signed an upload URL for any body, checked nothing when the upload finished, and let anyone finish any file. When a project moves to this version of Moopa:

1. **Sync the schema** (System → Schema): it adds the `moo_file_upload` table. Without it every upload fails.
2. **Move each upload endpoint to `file_upload`**: `answer(request.data, owner, kinds, max_bytes)`, naming the owner and the kinds the field accepts (the `moopa-routes` skill, File Upload Endpoint). A finished upload answers `{ success, file }`, not the bare file.
3. **PUT with the `headers` the start returns**, not the file's own type. Moopa's `fileUpload` component and its own pages already do. An upload sending another Content-Type is refused by the store (403).
4. **Schedule `application.lib.file_upload.sweep()`**, daily.
5. **Redeploy the signed assets Worker** from `config/init/cloudflare-signed-assets-worker.js`, so raw assets carry `nosniff` and only media and PDFs open inline.

### Upgrading to checked video uploads

`moo_video`'s `uploadVideoInit()` is gone, and `uploadVideoComplete(data, source)` is `sendToStream(video_id, source)`: the old start signed an upload URL for any body, and `handleVideoAction()` finished any video it was given an id for. When a project moves to this version:

1. **Sync the schema**: it adds the `moo_video_upload` table.
2. **Start and finish video uploads through `video_upload`**, naming the owner; `handleVideoAction()` throws for anything but a poll or a delete.
3. **PUT with the `headers` the start returns.**
4. **Schedule `application.lib.video_upload.sweep()`**, daily, after letting go of any `abandoned()` video a record refers to.
