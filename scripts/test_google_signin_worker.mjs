// Run with node scripts/test_google_signin_worker.mjs. Only the Google token exchange is stubbed.
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import worker, { unseal } from "../config/init/cloudflare-google-signin-worker.js";

const origin = "https://auth.example.com";
const env = {
  GOOGLE_CLIENT_ID: "test-client",
  MOOPA_AUTH_KEY: randomUUID(),
  LOCALHOST_ASSERTION_KEY: randomUUID(),
  ALLOWED_RETURN_HOSTS: ".dev.example.com",
};
const state = randomUUID();
function start(target, settings = env) {
  const query = new URLSearchParams({ return_to: target, state });
  return worker.fetch(new Request(origin + "/google/start?" + query), settings);
}

globalThis.fetch = async (url, options) => {
  assert.equal(url, "https://oauth2.googleapis.com/token");
  assert.equal(new URLSearchParams(options.body).get("redirect_uri"), origin + "/google/callback");
  const claims = { iss: "https://accounts.google.com", aud: env.GOOGLE_CLIENT_ID,
    email_verified: true, email: "user@example.com", exp: Date.now() / 1000 + 60 };
  return Response.json({ id_token: "test." + Buffer.from(JSON.stringify(claims)).toString("base64url") + ".test" });
};

async function roundTrip(target, settings, key) {
  const response = await start(target, settings);
  assert.equal(response.status, 302);
  const google = new URL(response.headers.get("Location"));
  assert.equal(google.origin, "https://accounts.google.com");
  const cookie = response.headers.get("Set-Cookie").split(";")[0];
  const callback = new URL(google.searchParams.get("redirect_uri"));
  callback.search = new URLSearchParams({ state: google.searchParams.get("state"), code: "test" });
  const result = await worker.fetch(new Request(callback, { headers: { cookie } }), settings);
  assert.equal(result.status, 303);
  const back = new URL(result.headers.get("Location"));
  const signed = back.searchParams.get("google");
  back.searchParams.delete("google");
  assert.equal(back.href, target);
  const assertion = await unseal(key, "assertion", signed);
  assert.equal(assertion?.aud, back.origin);
  assert.equal(assertion.state, state);
  const other = key === env.MOOPA_AUTH_KEY ? env.LOCALHOST_ASSERTION_KEY : env.MOOPA_AUTH_KEY;
  assert.equal(await unseal(other, "assertion", signed), null);
  assert.equal(await unseal(env.LOCALHOST_ASSERTION_KEY, "cookie", cookie.split("=")[1]), null);
}

for (const host of ["hub", "field-123"]) {
  await roundTrip("https://" + host + ".dev.example.com/login/", env, env.MOOPA_AUTH_KEY);
}
for (const host of ["http://localhost:8888", "https://hub.localhost", "http://127.0.0.1"]) {
  await roundTrip(host + "/login/", env, env.LOCALHOST_ASSERTION_KEY);
}
await roundTrip("https://hub.localhost/login/", { ...env, LOCALHOST_ASSERTION_KEY: undefined }, env.MOOPA_AUTH_KEY);
for (const host of ["http://hub.dev.example.com", "https://dev.example.com",
  "https://hub.dev.example.com.invalid", "https://other.example.com"]) {
  assert.equal((await start(host + "/login/")).status, 400);
}
console.log("Google sign-in return hosts, callback and key separation passed");
