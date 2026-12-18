// Regression harness for the signed assets Worker (config/init/cloudflare-signed-assets-worker.js): what a raw
// asset (/a/) answers, by the type it was stored with, what a page of a PDF (/p/) asks of the PDF service, and how
// published files (PUBLIC_SITES) answer, and that without that setting nothing changes. Media and PDFs open in the browser; anything else, an SVG
// included, is a download, so a signed link can never show a page on the asset hostname; and every answer is
// nosniff. Runs the Worker's own fetch() against an in-memory bucket and a test signing key, on Node 20 or later.
//
// Run from Moopa's root:
//   node scripts/test_assets_worker.mjs

import { createHash, createHmac, randomBytes, webcrypto } from "node:crypto";

if (!globalThis.crypto) globalThis.crypto = webcrypto;

const worker = (await import(new URL("../config/init/cloudflare-signed-assets-worker.js", import.meta.url))).default;

const KEY_B64 = Buffer.from("test-signing-key-for-the-harness-only").toString("base64");
const objects = new Map();
const env = {
  SIGNING_KEY_B64: KEY_B64,
  ASSETS_BUCKET: {
    async get(key) {
      const object = objects.get(key);
      if (!object) return null;
      return {
        body: object.body,
        size: object.body.length,
        etag: "e",
        httpMetadata: { contentType: object.contentType },
        async arrayBuffer() { return object.body.buffer.slice(object.body.byteOffset, object.body.byteOffset + object.body.length); },
      };
    },
    async head(key) {
      const object = objects.get(key);
      return object ? { size: object.body.length, httpMetadata: { contentType: object.contentType } } : null;
    },
  },
};

async function hmacHex(message) {
  const key = await crypto.subtle.importKey("raw", Buffer.from(KEY_B64, "base64"), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const signature = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(message));
  return Buffer.from(signature).toString("hex");
}

// A signed URL for a key (a raw asset, /a/, unless another kind is named), as the CFML and SQL signers make it: the
// decoded path and the query without sig.
async function signedUrl(key, kind = "a") {
  const exp = Math.floor(Date.now() / 1000) + 600;
  const path = `/${kind}/${key}`;
  const sig = await hmacHex(`${path}?exp=${exp}`);
  return `https://assets.example.com${encodeURI(path)}?exp=${exp}&sig=${sig}`;
}

let failures = 0;
let checks = 0;
function check(label, actual, expected) {
  checks++;
  if (actual === expected) {
    console.log(`PASS  ${label}`);
  } else {
    failures++;
    console.log(`FAIL  ${label} (expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)})`);
  }
}

async function fetchAsset(key, contentType) {
  objects.set(key, { body: Buffer.from("<html><script>alert(1)</script></html>"), contentType });
  return worker.fetch(new Request(await signedUrl(key)), env, { waitUntil() {} });
}

const inline = [
  ["photos/house.jpg", "image/jpeg"],
  ["photos/house.heic", "image/heic"],
  ["docs/contract.pdf", "application/pdf"],
  ["clips/walkthrough.mp4", "video/mp4"],
  ["clips/voice.m4a", "audio/mp4"],
];
for (const [key, type] of inline) {
  const response = await fetchAsset(key, type);
  check(`${type} answers 200`, response.status, 200);
  check(`${type} opens in the browser`, response.headers.get("Content-Disposition"), null);
  check(`${type} is nosniff`, response.headers.get("X-Content-Type-Options"), "nosniff");
}

const downloads = [
  ["uploads/page.html", "text/html", 'attachment; filename="page.html"'],
  ["uploads/drawing.svg", "image/svg+xml", 'attachment; filename="drawing.svg"'],
  ["uploads/photo.jpg", "text/html; charset=utf-8", 'attachment; filename="photo.jpg"'],
  ["uploads/script.js", "application/javascript", 'attachment; filename="script.js"'],
  ["uploads/odd name \"x\".bin", "application/octet-stream", 'attachment; filename="odd_name__x_.bin"'],
];
for (const [key, type, disposition] of downloads) {
  const response = await fetchAsset(key, type);
  check(`${type} answers 200`, response.status, 200);
  check(`${type} is a download, whatever its name`, response.headers.get("Content-Disposition"), disposition);
  check(`${type} is nosniff`, response.headers.get("X-Content-Type-Options"), "nosniff");
}

// A page of a PDF as an image (/p/). The PDF service (the PDF_PAGES binding) is a stand-in that records what it
// was asked for; nothing is in the edge cache.
globalThis.caches = { default: { async match() {}, async put() {} } };
const rendered = [];
const pdfPages = {
  async fetch(url, init) {
    const asked = JSON.parse(init.body);
    rendered.push({ path: new URL(url).pathname, method: init.method, ...asked });
    if (asked.page === 9) return new Response("No such page", { status: 404 });
    return new Response("PNG", { status: 200, headers: { "Content-Type": "image/png" } });
  },
};
const pdfEnv = { ...env, PDF_PAGES: pdfPages };
// A signed /p/ URL with options, as the SQL signer makes it: the query sorted by name, signed without sig.
async function signedPageUrl(key, options) {
  const params = { ...options, exp: String(Math.floor(Date.now() / 1000) + 600) };
  const query = Object.keys(params).sort().map((name) => `${name}=${params[name]}`).join("&");
  const path = `/p/${key}`;
  return `https://assets.example.com${encodeURI(path)}?${query}&sig=${await hmacHex(`${path}?${query}`)}`;
}
objects.set("docs/contract.pdf", { body: Buffer.from("%PDF-1.7 a contract"), contentType: "application/pdf" });
objects.set("photos/house.jpg", { body: Buffer.from("a photo"), contentType: "image/jpeg" });

const noBinding = await worker.fetch(new Request(await signedPageUrl("docs/contract.pdf", { render: "400" })), env, { waitUntil() {} });
check("/p/ without the PDF_PAGES binding says so", await noBinding.text(), "Missing PDF_PAGES binding");
check("...as a failure", noBinding.status, 500);

const page = await worker.fetch(new Request(await signedPageUrl("docs/contract.pdf", { page: "2", render: "400" })), pdfEnv, { waitUntil() {} });
check("/p/ with render answers the page", page.status, 200);
check("...as a PNG", page.headers.get("Content-Type"), "image/png");
check("...and is nosniff", page.headers.get("X-Content-Type-Options"), "nosniff");
check("...having asked the PDF service for the page at that width", JSON.stringify({ path: rendered.at(-1).path, method: rendered.at(-1).method, page: rendered.at(-1).page, width: rendered.at(-1).width }), JSON.stringify({ path: "/page", method: "POST", page: 2, width: 400 }));
// The address the service is given to read the PDF from is this Worker's own, signed: asked for, it answers the file.
const source = await worker.fetch(new Request(rendered.at(-1).source), env, { waitUntil() {} });
check("...and given it an address that answers the PDF", `${source.status} ${await source.text()}`, "200 %PDF-1.7 a contract");
check("...an address of the raw asset", new URL(rendered.at(-1).source).pathname, "/a/docs/contract.pdf");

const firstPage = await worker.fetch(new Request(await signedPageUrl("docs/contract.pdf", { render: "400" })), pdfEnv, { waitUntil() {} });
check("/p/ without a page is page 1", firstPage.status === 200 && rendered.at(-1).page, 1);

const noSuchPage = await worker.fetch(new Request(await signedPageUrl("docs/contract.pdf", { page: "9", render: "400" })), pdfEnv, { waitUntil() {} });
check("a page the PDF doesn't have is not found", noSuchPage.status, 404);

const notPdf = await worker.fetch(new Request(await signedPageUrl("photos/house.jpg", { render: "400" })), pdfEnv, { waitUntil() {} });
check("/p/ of a file that isn't a PDF is refused", notPdf.status, 415);

const missing = await worker.fetch(new Request(await signedPageUrl("docs/gone.pdf", { render: "400" })), pdfEnv, { waitUntil() {} });
check("/p/ of a file the bucket doesn't hold is not found", missing.status, 404);

for (const [label, options] of [["a render too wide", { render: "5000" }], ["a page that isn't a number", { page: "x", render: "400" }]]) {
  const refused = await worker.fetch(new Request(await signedPageUrl("docs/contract.pdf", options)), pdfEnv, { waitUntil() {} });
  check(`${label} is refused`, refused.status, 400);
}

const tooLarge = await worker.fetch(new Request(await signedPageUrl("docs/contract.pdf", { render: "400" })), { ...pdfEnv, MAX_PDF_PAGE_BYTES: "10" }, { waitUntil() {} });
check("a PDF over the size limit is refused", tooLarge.status, 413);

// A resized page: image resizing is asked for this Worker's own rendering of the page, at an address signed here.
// The resizing fetch is a stand-in that follows that address back into the Worker, as Cloudflare does.
const realFetch = globalThis.fetch;
const resizes = [];
globalThis.fetch = async (source, init) => {
  resizes.push({ source: new URL(source), image: init.cf.image });
  return worker.fetch(new Request(source), pdfEnv, { waitUntil() {} });
};
const thumb = await worker.fetch(new Request(await signedPageUrl("docs/contract.pdf", { fit: "cover", height: "120", page: "3", width: "120" })), pdfEnv, { waitUntil() {} });
globalThis.fetch = realFetch;
check("a resized /p/ answers", thumb.status, 200);
check("...resized as asked", JSON.stringify(resizes[0].image), JSON.stringify({ fit: "cover", width: 120, height: 120 }));
check("...from its own rendering of that page", `${resizes[0].source.pathname} page=${resizes[0].source.searchParams.get("page")}`, "/p/docs/contract.pdf page=3");
check("...wide enough to cut the size from", resizes[0].source.searchParams.get("render"), "400");
check("...which the PDF service rendered", JSON.stringify({ page: rendered.at(-1).page, width: rendered.at(-1).width }), JSON.stringify({ page: 3, width: 400 }));

// A resized image (/i/) comes in the newest format the browser's Accept header takes, named to image resizing
// (a Worker's resizing fetch doesn't choose one itself), and each format is cached at an address of its own.
const formats = [];
const cachedAt = [];
globalThis.caches = { default: { async match() {}, async put(key) { cachedAt.push(new URL(key.url).searchParams.get("__format")); } } };
globalThis.fetch = async (source, init) => {
  formats.push(init.cf.image.format);
  return new Response("resized", { status: 200, headers: { "Content-Type": "image/png" } });
};
for (const [accept, expected] of [
  ["image/avif,image/webp,image/apng,image/*,*/*;q=0.8", "avif"],
  ["image/webp,image/png,*/*;q=0.8", "webp"],
  ["image/png,*/*", undefined],
  [null, undefined],
]) {
  const headers = accept ? { Accept: accept } : {};
  const resized = await worker.fetch(new Request(`${await signedUrl("photos/house.jpg", "i")}`, { headers }), env, { waitUntil() {} });
  check(`a resized image for Accept "${accept}" answers`, resized.status, 200);
  check("...in that format", formats.at(-1), expected);
  check("...cached by that format", cachedAt.at(-1) ?? undefined, expected ?? undefined);
  check("...and varies by Accept", resized.headers.get("Vary"), "Accept");
}
globalThis.fetch = realFetch;

// A thumbnail (/i/) or a PDF's text (/m/) already in the edge cache: the Workers runtime hands back a cached answer
// whose headers can't be changed, so the Worker must still add its own without throwing.
class ImmutableHeaders extends Headers {
  set() { throw new TypeError("Can't modify immutable headers."); }
  append() { throw new TypeError("Can't modify immutable headers."); }
}
globalThis.caches = {
  default: {
    async match() {
      const cached = new Response("cached thumbnail", { status: 200 });
      Object.defineProperty(cached, "headers", { value: new ImmutableHeaders({ "Content-Type": "image/webp" }) });
      return cached;
    },
    async put() {},
  },
};
for (const kind of ["i", "m"]) {
  const response = await worker.fetch(new Request(await signedUrl("photos/house.jpg", kind)), { ...env, AI: { toMarkdown() {} } }, { waitUntil() {} });
  check(`a cached /${kind}/ answer is served`, response.status, 200);
  check(`...with its own body`, await response.text(), "cached thumbnail");
  check(`...and is nosniff`, response.headers.get("X-Content-Type-Options"), "nosniff");
}

// Published files (PUBLIC_SITES). The bucket stand-in answers as R2 does: head() without a body; get() with onlyIf
// (an If-None-Match list, or *), answering the object without a body when it failed; a range past the end throws; and
// a malformed If-None-Match throws.
function r2Matches(header, etag) {
  const value = header.trim();
  return value === "*" || (value.match(/(W\/)?"[^"]*"/g) || []).some((tag) => tag.replace(/^W\//, "") === `"${etag}"`);
}
let bodyGets = 0;
let onHead = null;
const r2Conditions = [];
const publishedBucket = {
  async get(key, options = {}) {
    bodyGets++;
    const object = objects.get(key);
    if (!object) return null;
    const etag = object.etag || "e1";
    const meta = { size: object.body.length, etag, httpEtag: `"${etag}"`, httpMetadata: { contentType: object.contentType } };
    const ifNoneMatch = options.onlyIf instanceof Headers ? options.onlyIf.get("If-None-Match") : null;
    if (ifNoneMatch && !/^\s*(\*|(W\/)?"[\x21\x23-\x7e]*"(\s*,\s*(W\/)?"[\x21\x23-\x7e]*")*)\s*$/.test(ifNoneMatch)) throw new Error("bad If-None-Match");
    if (ifNoneMatch) r2Conditions.push(ifNoneMatch);
    if (ifNoneMatch && r2Matches(ifNoneMatch, etag)) return meta;
    let bytes = object.body;
    if (options.range) {
      const { offset = 0, length, suffix } = options.range;
      if (suffix === undefined && offset >= bytes.length) throw new Error("InvalidRange");
      if (suffix !== undefined) bytes = bytes.subarray(Math.max(0, bytes.length - suffix));
      else bytes = bytes.subarray(offset, length === undefined ? undefined : offset + length);
    }
    const body = new ReadableStream({ start(c) { c.enqueue(new Uint8Array(bytes)); c.close(); } });
    return { ...meta, body };
  },
  async head(key) {
    if (onHead) onHead(key);
    const object = objects.get(key);
    if (!object) return null;
    const etag = object.etag || "e1";
    return { size: object.body.length, etag, httpEtag: `"${etag}"`, httpMetadata: { contentType: object.contentType } };
  },
};
const publicEnv = { ...env, ASSETS_BUCKET: publishedBucket, PUBLIC_SITES: JSON.stringify({ "WWW.example.com": "www" }), ASSETS_ORIGIN: "https://assets.example.com" };
objects.set("public/www/datasheets/product.pdf", { body: Buffer.from("%PDF-1.7 a datasheet"), contentType: "application/pdf", etag: "d1" });
objects.set("public/www/images/product/front.webp", { body: Buffer.from("webp"), contentType: "image/webp", etag: "i1" });
objects.set("public/www/images/product/logo.png", { body: Buffer.from("<svg onload=alert(1)>"), contentType: "image/svg+xml" });
objects.set("public/www/pages/page.html", { body: Buffer.from("<script>alert(1)</script>"), contentType: "text/html" });
objects.set("public/www/scripts/app.js", { body: Buffer.from("alert(1)"), contentType: "application/javascript" });
objects.set("public/other/datasheets/secret.pdf", { body: Buffer.from("%PDF other site"), contentType: "application/pdf" });
objects.set("moo_file/2026-11/abc/private.pdf", { body: Buffer.from("%PDF private"), contentType: "application/pdf" });

const pub = (path, init) => worker.fetch(new Request(`https://www.example.com${path}`, init), publicEnv, { waitUntil() {} });

const datasheet = await pub("/datasheets/product.pdf");
check("a published file answers unsigned on its site (PUBLIC_SITES hostnames in any case)", `${datasheet.status} ${await datasheet.text()}`, "200 %PDF-1.7 a datasheet");
check("...as the type it was stored with", datasheet.headers.get("Content-Type"), "application/pdf");
check("...opening in the browser", datasheet.headers.get("Content-Disposition"), null);
check("...kept five minutes, since it can be replaced", datasheet.headers.get("Cache-Control"), "public, max-age=300");
check("...with an ETag to check it again", datasheet.headers.get("ETag"), '"d1"');
check("...readable by any page", datasheet.headers.get("Access-Control-Allow-Origin"), "*");
check("...and nosniff", datasheet.headers.get("X-Content-Type-Options"), "nosniff");

for (const [label, value] of [["the current ETag", '"d1"'], ["a list holding it", '"old", "d1"'], ["it, weak", 'W/"d1"'], ["*", "*"]]) {
  const answer = await pub("/datasheets/product.pdf", { headers: { "If-None-Match": value } });
  check(`If-None-Match with ${label} is answered 304`, answer.status, 304);
}
check("...with its ETag", (await pub("/datasheets/product.pdf", { headers: { "If-None-Match": '"d1"' } })).headers.get("ETag"), '"d1"');
const changed = await pub("/datasheets/product.pdf", { headers: { "If-None-Match": '"old"' } });
check("an older copy gets the file", changed.status, 200);
const rangedCurrent = await pub("/datasheets/product.pdf", { headers: { "If-None-Match": '"d1"', Range: "bytes=0-3" } });
check("If-None-Match is answered before a range", rangedCurrent.status, 304);

const ranged = await pub("/datasheets/product.pdf", { headers: { Range: "bytes=0-3" } });
check("a range is answered 206", `${ranged.status} ${await ranged.text()}`, "206 %PDF");
check("...saying which bytes", ranged.headers.get("Content-Range"), "bytes 0-3/20");
const rangedSame = await pub("/datasheets/product.pdf", { headers: { Range: "bytes=0-3", "If-Range": '"d1"' } });
check("a range for this version (If-Range) is answered 206", rangedSame.status, 206);
const rangedOld = await pub("/datasheets/product.pdf", { headers: { Range: "bytes=0-3", "If-Range": '"old"' } });
check("a range for a replaced version gets the whole file", `${rangedOld.status} ${await rangedOld.text()}`, "200 %PDF-1.7 a datasheet");
const pastEnd = await pub("/datasheets/product.pdf", { headers: { Range: "bytes=500-" } });
check("a range past the end is 416", pastEnd.status, 416);
const pastEndOld = await pub("/datasheets/product.pdf", { headers: { Range: "bytes=500-", "If-Range": '"old"' } });
check("a range past the end of a smaller replacement (If-Range) gets the whole file", `${pastEndOld.status} ${await pastEndOld.text()}`, "200 %PDF-1.7 a datasheet");
objects.set("public/www/datasheets/shrinks.pdf", { body: Buffer.from("%PDF-1.7 a longer first version"), contentType: "application/pdf", etag: "s1" });
onHead = (key) => {
  if (key === "public/www/datasheets/shrinks.pdf" && objects.get(key).etag === "s1") {
    onHead = null;
    queueMicrotask(() => objects.set(key, { body: Buffer.from("%PDF v2"), contentType: "application/pdf", etag: "s2" }));
  }
};
const shrunk = await pub("/datasheets/shrinks.pdf", { headers: { Range: "bytes=20-25" } });
onHead = null;
check("a file replaced by a smaller one between the look and the ranged read gets the whole new file", `${shrunk.status} ${await shrunk.text()}`, "200 %PDF v2");
const pastEndCurrent = await pub("/datasheets/product.pdf", { headers: { Range: "bytes=500-", "If-None-Match": '"d1"' } });
check("a current copy is answered 304 before a range past the end", pastEndCurrent.status, 304);
const withEmpty = await pub("/datasheets/product.pdf", { headers: { "If-None-Match": ', "d1"' } });
check("an If-None-Match list with an empty element still matches", withEmpty.status, 304);
const padded = `"d1",${" ".repeat(100000)}x`;
const paddedStart = performance.now();
const paddedAnswer = await pub("/datasheets/product.pdf", { method: "HEAD", headers: { "If-None-Match": padded } });
const paddedMs = performance.now() - paddedStart;
check("a malformed If-None-Match padded with spaces is ignored", paddedAnswer.status, 200);
check("...in linear time, not backtracking (under 50 ms)", paddedMs < 50, true);
await pub("/datasheets/product.pdf", { headers: { "If-None-Match": ' , "old,legacy" ,, W/"zz"' } });
check("...and R2 is given the tags as a clean list", r2Conditions.at(-1), '"old,legacy", W/"zz"');
for (const [label, init] of [["GET", {}], ["HEAD", { method: "HEAD" }], ["a ranged GET", { headers: { Range: "bytes=0-3" } }]]) {
  const headers = { ...(init.headers || {}), "If-None-Match": '"old,legacy", W/"d1"' };
  const quotedComma = await pub("/datasheets/product.pdf", { ...init, headers });
  check(`a tag with a comma inside its quotes, then the current one, is 304 (${label})`, quotedComma.status, 304);
}
for (const value of ["abc", '"unclosed', '""d1""', '"a b"']) {
  const malformed = await pub("/datasheets/product.pdf", { headers: { "If-None-Match": value } });
  check(`a malformed If-None-Match (${value}) is ignored`, malformed.status, 200);
}

const getsBeforeHead = bodyGets;
const headAnswer = await pub("/datasheets/product.pdf", { method: "HEAD" });
check("HEAD answers without a body", `${headAnswer.status} ${(await headAnswer.text()).length} ${headAnswer.headers.get("Content-Length")}`, "200 0 20");
check("...having opened no body", bodyGets - getsBeforeHead, 0);
const headCurrent = await pub("/datasheets/product.pdf", { method: "HEAD", headers: { "If-None-Match": '"d1"' } });
check("HEAD with the current ETag is 304", headCurrent.status, 304);
const post = await pub("/datasheets/product.pdf", { method: "POST" });
check("anything but GET or HEAD is refused", post.status, 405);

const publishedPage = await pub("/pages/page.html");
check("a published page is a download", publishedPage.headers.get("Content-Disposition"), 'attachment; filename="page.html"');
check("...typed so it can't be used as anything on the site", publishedPage.headers.get("Content-Type"), "application/octet-stream");
const publishedScript = await pub("/scripts/app.js");
check("a published script can't be loaded as one", publishedScript.headers.get("Content-Type"), "application/octet-stream");
objects.set("public/www/images/product/mixed.png", { body: Buffer.from("<script>alert(1)</script>"), contentType: "image/png; x=1, text/html" });
const mixed = await pub("/images/product/mixed.png");
check("a stored type with another after it goes out as the checked type only", mixed.headers.get("Content-Type"), "image/png");
objects.set("public/www/images/product/listed.png", { body: Buffer.from("<script>alert(1)</script>"), contentType: "image/png, text/html" });
const listed = await pub("/images/product/listed.png");
check("a stored type that is a list is a download", listed.headers.get("Content-Type"), "application/octet-stream");

for (const [label, path] of [
  ["an address the site hasn't published", "/datasheets/missing.pdf"],
  ["a signed asset's path, unsigned", "/a/moo_file/2026-11/abc/private.pdf"],
  ["another site's file, by climbing out", "/datasheets/..%2F..%2Fother/datasheets/secret.pdf"],
  ["a path with ..", "/datasheets/../../other/datasheets/secret.pdf"],
  ["an encoded slash", "/datasheets%2Fproduct.pdf"],
  ["any percent-encoding (one address per file)", "/datasheets/%70roduct.pdf"],
  ["an empty segment", "/datasheets//product.pdf"],
  ["a directory", "/datasheets/"],
  ["a key longer than R2 allows", `/datasheets/${"a".repeat(190)}/${"b".repeat(190)}/${"c".repeat(190)}/${"d".repeat(190)}/${"e".repeat(190)}/${"f".repeat(190)}.pdf`],
]) {
  const refused = await pub(path);
  check(`${label} is not found`, refused.status, 404);
}

const signedOnSite = await worker.fetch(new Request((await signedUrl("moo_file/2026-11/abc/private.pdf")).replace("assets.example.com", "www.example.com")), publicEnv, { waitUntil() {} });
check("a signed link on a published site's hostname reaches nothing private", signedOnSite.status, 404);
const signedOnAssets = await worker.fetch(new Request(await signedUrl("moo_file/2026-11/abc/private.pdf")), publicEnv, { waitUntil() {} });
check("...while it still works on the assets hostname", signedOnAssets.status, 200);
const unsignedPublicKey = await worker.fetch(new Request("https://assets.example.com/a/public/www/datasheets/product.pdf"), publicEnv, { waitUntil() {} });
check("the assets hostname still wants a signature, for published keys too", unsignedPublicKey.status, 401);
const otherHost = await worker.fetch(new Request("https://elsewhere.example.com/datasheets/product.pdf"), publicEnv, { waitUntil() {} });
check("a hostname PUBLIC_SITES doesn't name publishes nothing", otherHost.status, 404);
const prototypeHost = await worker.fetch(new Request("https://constructor/datasheets/product.pdf"), publicEnv, { waitUntil() {} });
check("...nor does a hostname that names an object property", prototypeHost.status, 404);

// Without PUBLIC_SITES: what the Worker answered before published files, header for header.
const withoutSetting = await worker.fetch(new Request("https://www.example.com/datasheets/product.pdf"), env, { waitUntil() {} });
check("without PUBLIC_SITES nothing is published", withoutSetting.status, 404);
const signedWithout = await worker.fetch(new Request(await signedUrl("moo_file/2026-11/abc/private.pdf")), env, { waitUntil() {} });
check("...signed links answer as before", signedWithout.status, 200);
check("...with the unquoted ETag they had", signedWithout.headers.get("ETag"), "e");
check("...kept until they expire, as before", /^public, max-age=\d+, s-maxage=\d+$/.test(signedWithout.headers.get("Cache-Control")) && signedWithout.headers.get("Expires") !== null, true);

for (const [label, value] of [["not JSON", "{www"], ["a list", "[]"], ["a bad site name", JSON.stringify({ "www.example.com": "../x" })]]) {
  const brokenEnv = { ...publicEnv, PUBLIC_SITES: value };
  const broken = await worker.fetch(new Request("https://www.example.com/datasheets/product.pdf"), brokenEnv, { waitUntil() {} });
  check(`PUBLIC_SITES ${label} fails loudly`, broken.status, 500);
  const stillSigned = await worker.fetch(new Request(await signedUrl("moo_file/2026-11/abc/private.pdf")), brokenEnv, { waitUntil() {} });
  check("...while signed links keep working", stillSigned.status, 200);
  const signedMissing = await worker.fetch(new Request(await signedUrl("moo_file/2026-11/abc/gone.pdf")), brokenEnv, { waitUntil() {} });
  check("...and a signed link to a missing file is still a 404", signedMissing.status, 404);
}

// Resized published images: only raster images, only the fixed widths, looked up before the resizer is asked,
// read through the assets hostname at one address per version, kept at the edge per address, width and version.
const resized = [];
const cache = new Map();
globalThis.caches = { default: { async match(key) { return cache.get(key.url)?.clone(); }, async put(key, response) { cache.set(key.url, response); } } };
let resizerSaysResized = true;
let resizerNote = "internal=ok/- q=0 n=1 c=1";
let replaceDuringResize = null;
globalThis.fetch = async (source, init) => {
  resized.push({ source: new URL(source), image: init.cf.image });
  const original = await worker.fetch(new Request(source), publicEnv, { waitUntil() {} });
  if (replaceDuringResize) replaceDuringResize();
  const headers = { "Content-Type": original.headers.get("Content-Type") };
  if (resizerSaysResized) headers["Cf-Resized"] = resizerNote;
  return new Response(original.body, { status: original.status, headers });
};
const pending = [];
const resizeCtx = { waitUntil(p) { pending.push(p); } };
const image = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=800&utm_source=x"), publicEnv, resizeCtx);
await Promise.all(pending);
check("a published image at an offered width answers", `${image.status} ${await image.text()}`, "200 webp");
check("...resized to it", JSON.stringify(resized[0].image), JSON.stringify({ width: 800, fit: "scale-down" }));
check("...from the original, read through the assets hostname", `${resized[0].source.host} ${resized[0].source.pathname}`, "assets.example.com /a/public/www/images/product/front.webp");
check("...at an address that names its version and never changes", `${resized[0].source.searchParams.get("exp")} ${resized[0].source.searchParams.get("v")}`, "253402300799 i1");
check("...kept at the edge under its address, width and version", [...cache.keys()][0], "https://www.example.com/images/product/front.webp?width=800&v=i1");
check("...five minutes in a browser", image.headers.get("Cache-Control"), "public, max-age=300");
check("...with an ETag for this version and width", image.headers.get("ETag"), '"i1-w800"');

const again = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=800"), publicEnv, resizeCtx);
const headResized = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=800", { method: "HEAD" }), publicEnv, resizeCtx);
check("asked again, GET and HEAD come from the edge, the resizer asked once", `${again.status} ${headResized.status} ${resized.length}`, "200 200 1");
const [warmKey, warmEntry] = [...cache.entries()][0];
cache.set(warmKey, new Response(await warmEntry.clone().arrayBuffer(), { headers: { "Content-Type": "image/webp", Age: "86400", "X-Cache-Thing": "1" } }));
const aged = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=800"), publicEnv, resizeCtx);
check("an edge copy goes out with only what describes it", `${aged.headers.get("Age")} ${aged.headers.get("X-Cache-Thing")} ${aged.headers.get("ETag")} ${aged.headers.get("Cache-Control")}`, 'null null "i1-w800" public, max-age=300');
const currentResized = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=800", { headers: { "If-None-Match": '"i1-w800"' } }), publicEnv, resizeCtx);
check("a browser holding this width of this version is answered 304", currentResized.status, 304);

for (const [label, path, status] of [
  ["a width not offered", "/images/product/front.webp?width=801", 400],
  ["a PDF", "/datasheets/product.pdf?width=800", 415],
  ["an SVG at an image address", "/images/product/logo.png?width=800", 415],
  ["an image not published", "/images/product/gone.webp?width=800", 404],
]) {
  const answer = await pub(path);
  check(`${label} is refused (${status}) without asking the resizer`, `${answer.status} ${resized.length}`, `${status} 1`);
}
const noOrigin = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=640"), { ...publicEnv, ASSETS_ORIGIN: "" }, resizeCtx);
check("a resize without ASSETS_ORIGIN fails loudly", noOrigin.status, 500);
const siteOrigin = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=640"), { ...publicEnv, ASSETS_ORIGIN: "https://www.example.com" }, resizeCtx);
check("...as does one pointing at a published site", siteOrigin.status, 500);

resizerSaysResized = false;
const before = cache.size;
const unresized = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=1024"), publicEnv, resizeCtx);
await Promise.all(pending);
check("an image the zone didn't resize (no Cf-Resized) is answered", unresized.status, 200);
check("...and not kept at the edge", cache.size, before);
check("...nor by a browser, nor named as this version and width", `${unresized.headers.get("Cache-Control")} ${unresized.headers.get("ETag")}`, "no-store null");
resizerNote = "err=9401";
resizerSaysResized = true;
const softFail = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=1024"), publicEnv, resizeCtx);
await Promise.all(pending);
resizerNote = "internal=ok/- q=0 n=1 c=1";
check("a resize that failed softly (Cf-Resized err=) is not kept at the edge", `${softFail.status} ${cache.size === before} ${softFail.headers.get("ETag")}`, "200 true null");
resizerSaysResized = true;
replaceDuringResize = () => { objects.get("public/www/images/product/front.webp").etag = "i2"; };
const raced = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=1200"), publicEnv, resizeCtx);
await Promise.all(pending);
replaceDuringResize = null;
check("an image replaced while it was resized is answered", raced.status, 200);
check("...and not kept under the version looked up", [...cache.keys()].some((key) => key.includes("width=1200")), false);
const headMiss = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=1600", { method: "HEAD" }), publicEnv, resizeCtx);
await Promise.all(pending);
check("a HEAD that misses the edge fills it", `${headMiss.status} ${(await headMiss.text()).length} ${[...cache.keys()].some((key) => key.includes("width=1600&v=i2"))}`, "200 0 true");

globalThis.fetch = async () => new Response("bad gateway", { status: 502, headers: { "Content-Type": "text/plain" } });
const failed = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=320"), publicEnv, resizeCtx);
check("a failed resize is a 502", failed.status, 502);
check("...that nothing keeps", failed.headers.get("Cache-Control"), "no-store");
globalThis.fetch = async () => { throw new Error("network down"); };
const thrown = await worker.fetch(new Request("https://www.example.com/images/product/front.webp?width=480"), publicEnv, resizeCtx);
check("a resize that throws is a 502 that nothing keeps, nosniff", `${thrown.status} ${thrown.headers.get("Cache-Control")} ${thrown.headers.get("X-Content-Type-Options")}`, "502 no-store nosniff");
globalThis.fetch = realFetch;

const unsigned = await worker.fetch(new Request("https://assets.example.com/a/photos/house.jpg"), env, { waitUntil() {} });
check("an unsigned URL is refused", unsigned.status, 401);
check("...and its refusal is nosniff too", unsigned.headers.get("X-Content-Type-Options"), "nosniff");

// S3 at the fetch boundary, with no R2 binding and no network. Recompute SigV4 independently
// with Node crypto, including the exact URL path that reached the origin.
const s3Env = {
  SIGNING_KEY_B64: KEY_B64, PDF_PAGES: pdfPages, PUBLIC_SITES: publicEnv.PUBLIC_SITES,
  STORAGE_PROVIDER: "s3", S3_BUCKET_HOST: "bucket.example.com", S3_REGION: "us-east-1",
  S3_ACCESS_KEY_ID: randomBytes(8).toString("hex"), S3_SECRET_ACCESS_KEY: randomBytes(16).toString("hex"),
};
function validS3Request(url, { method, headers }) {
  const time = headers.get("x-amz-date");
  const day = time.slice(0, 8);
  const scope = day + "/us-east-1/s3/aws4_request";
  const hash = (s) => createHash("sha256").update(s).digest("hex");
  const mac = (key, s) => createHmac("sha256", key).update(s).digest();
  const signingKey = scope.split("/").reduce(mac, "AWS4" + s3Env.S3_SECRET_ACCESS_KEY);
  const names = "host;x-amz-content-sha256;x-amz-date";
  const canonical = `${method}\n${url.pathname}\n\nhost:${url.host}\nx-amz-content-sha256:${hash("")}\nx-amz-date:${time}\n\n${names}\n${hash("")}`;
  const signature = mac(signingKey, `AWS4-HMAC-SHA256\n${time}\n${scope}\n${hash(canonical)}`).toString("hex");
  return headers.get("x-amz-content-sha256") === hash("") &&
    headers.get("Authorization") === `AWS4-HMAC-SHA256 Credential=${s3Env.S3_ACCESS_KEY_ID}/${scope}, SignedHeaders=${names}, Signature=${signature}`;
}
const reads = [];
globalThis.fetch = async (source, init) => {
  const url = new URL(source);
  if (init.cf?.image) {
    const imageSource = await s3Request(source);
    check("resizer can read signed original", imageSource.status, 200);
    return new Response("thumbnail", { headers: { "Content-Type": "image/jpeg" } });
  }
  if ("cache" in init) throw new TypeError("Older Worker without cache_option_enabled");
  check("S3 origin reads bypass caching", init.cf?.cacheTtlByStatus?.["100-599"], -1);
  reads.push({ method: init.method, path: url.pathname });
  check("S3 uses only the configured HTTPS origin", url.origin, "https://bucket.example.com");
  check("S3 never follows redirects", init.redirect, "manual");
  check("S3 signs the exact read", validS3Request(url, init), true);
  const headers = { ETag: '"version"', "Content-Type": "application/pdf", "Content-Length": "5" };
  if (url.pathname.endsWith("/weak.pdf")) headers.ETag = 'W/"version"';
  if (url.pathname.endsWith("/replaced.pdf") && init.method === "GET") headers.ETag = 'W/"replacement"';
  if (url.pathname.endsWith("/broken.pdf")) headers.ETag = 'W/"version';
  if (url.pathname.endsWith(".jpg")) headers["Content-Type"] = "image/jpeg";
  if (url.pathname === "/missing") return new Response(null, { status: 404 });
  if (url.pathname === "/redirect") return Response.redirect("https://other.example.com");
  // This origin rejects conditional headers. The adapter must compare validators locally.
  if (init.headers.has("If-None-Match")) return new Response(null, { status: 400 });
  const range = init.headers.get("Range");
  if (range === "bytes=9-") return new Response(null, { status: 416 });
  if (range === "bytes=-2") return new Response("45", {
    status: 206, headers: { ...headers, "Content-Length": "2", "Content-Range": "bytes 3-4/5" },
  });
  return new Response(init.method === "HEAD" ? null : "12345", { headers });
};
const s3Request = (url, init, settings = s3Env) => worker.fetch(new Request(url, init), settings, { waitUntil() {} });
const original = await signedUrl("files/a b+é(1).pdf");
for (const invalid of [{ STORAGE_PROVIDER: "other" }, { S3_REGION: "" }, { S3_BUCKET_HOST: "example.com/path" }, { S3_SECRET_ACCESS_KEY: "" }]) {
  check("invalid storage configuration fails closed", (await s3Request(original, {}, { ...s3Env, ...invalid })).status, 500);
}
check("tampered link rejected", (await s3Request(original.replace("files/", "other/"))).status, 401);
check("no origin access on refusal", reads.length, 0);
check("raw S3 body", await (await s3Request(original)).text(), "12345");
check("encoded once", reads.at(-1).path, "/files/a%20b%2B%C3%A9%281%29.pdf");
check("metadata without a body", (await s3Request(original, { method: "HEAD" })).headers.get("Content-Length"), "5");
check("HEAD uses metadata only", reads.at(-1).method, "HEAD");
const partial = await s3Request(original, { headers: { Range: "bytes=-2" } });
check("suffix range reports total size", partial.headers.get("Content-Range"), "bytes 3-4/5");
check("range body", await partial.text(), "45");
check("unsatisfiable range", (await s3Request(original, { headers: { Range: "bytes=9-" } })).status, 416);
check("ignored range refused", (await s3Request(original, { headers: { Range: "bytes=0-1" } })).status, 502);
check("S3 missing", (await s3Request(await signedUrl("missing"))).status, 404);
check("S3 redirect refused", (await s3Request(await signedUrl("redirect"))).status, 502);
check("published file condition", (await s3Request("https://www.example.com/docs/info.pdf", { headers: { "If-None-Match": '"version"' } })).status, 304);
check("published key scoped to site", reads.at(-1).path, "/public/www/docs/info.pdf");
check("PDF service with S3", (await s3Request(await signedPageUrl("sample.pdf", { render: "400" }))).status, 200);
check("PDF checks metadata first", reads.at(-1).method, "HEAD");
const weakUrl = "https://www.example.com/docs/weak.pdf";
const weakOriginal = await s3Request(await signedUrl("docs/weak.pdf"));
check("signed file preserves weak validator", weakOriginal.headers.get("ETag"), 'W/"version"');
check("malformed validator fails closed", (await s3Request(await signedUrl("docs/broken.pdf"))).status, 502);
for (const method of ["HEAD", "GET"]) {
  const unchanged = await s3Request(weakUrl, { method, headers: { "If-None-Match": '"version"' } });
  check(`weak ${method} validator matches`, unchanged.status, 304);
  check(`weak ${method} validator retained on 304`, unchanged.headers.get("ETag"), 'W/"version"');
}
for (const tag of ['W/"version"', '"old", W/"version"', '*']) {
  const before = reads.length;
  const cached = await s3Request(weakUrl, { headers: { "If-None-Match": tag } });
  check("S3 revalidation uses weak comparison", cached.status, 304);
  check("matching validator only needs metadata", reads.slice(before).map((r) => r.method).join(), "HEAD");
}
const s3Changed = await s3Request(weakUrl, { headers: { "If-None-Match": 'W/"old"' } });
check("stale validator gets current body", await s3Changed.text(), "12345");
const replacedDuringGet = await s3Request("https://www.example.com/docs/replaced.pdf", {
  headers: { "If-None-Match": '"replacement"' },
});
check("revalidation checks the downloaded version too", replacedDuringGet.status, 304);
check("revalidation returns the replacement validator", replacedDuringGet.headers.get("ETag"), 'W/"replacement"');
const plainRange = await s3Request(weakUrl, { headers: { Range: "bytes=-2" } });
check("plain range accepts a weak validator", plainRange.status, 206);
check("plain range serves only requested bytes", await plainRange.text(), "45");
check("plain range includes current extent", plainRange.headers.get("Content-Range"), "bytes 3-4/5");
check("plain range preserves weak validator", plainRange.headers.get("ETag"), 'W/"version"');
const weakRange = await s3Request(weakUrl, { headers: { Range: "bytes=-2", "If-Range": '"version"' } });
check("weak validator cannot resume a byte range", weakRange.status, 200);
check("weak range fallback includes whole representation", await weakRange.text(), "12345");
check("weak range fallback retains weak validator", weakRange.headers.get("ETag"), 'W/"version"');
const thumbnailUrl = await signedUrl("photos/100%.jpg", "i");
const beforeThumb = reads.length;
check("S3 thumbnail", await (await s3Request(thumbnailUrl)).text(), "thumbnail");
check("resizer reads the exact key", reads.at(-1).path, "/photos/100%25.jpg");
check("cached S3 thumbnail", await (await s3Request(thumbnailUrl)).text(), "thumbnail");
check("one S3 read across both thumbnails", reads.length - beforeThumb, 1);
globalThis.fetch = realFetch;

console.log(`\n${checks} checks, ${failures} failing`);
process.exit(failures ? 1 : 0);
