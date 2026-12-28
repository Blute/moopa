# Sign-in

Moopa signs people in without passwords. They enter their email; Moopa emails them a link; opening it on any device (a phone is fine) shows which device asked to sign in, with **Approve** and **Not me**. The page they asked from checks while it's on screen (not while its tab is hidden, so the database can rest), notices within a couple of seconds and offers **Continue**, which signs that browser in for 30 days (or the project's own [stay length](#how-long-a-stay-lasts)). It checks every 2 seconds for the first minute, every 5 to five minutes, then every 15 until the request ends: an email with no account gets the same page (saying otherwise would tell anyone which emails have accounts), and a tab left open on one asks rarely. The request ends after 15 minutes, which stops the checks.

It lives in `lib/signin.cfc` (`application.lib.signin`) and the table `moo_signin_request`. Its pages render in `tags/moopa_bare.cfm`'s split layout: a "Welcome back" panel in the project's shell colours and logo beside the step, which on a phone becomes a header with the step on a sheet below it. The asking browser's pages are numbered (step 1 of 3: the email; 2: waiting; 3: continue).

The email's subject ends with the time it was asked for, in the asker's time zone (`Sign in to <project> at 8:35am`; the browser sends its zone, else Cloudflare's `CF-Timezone`, else UTC), so each email is its own thread rather than one long one where mail apps fold away the repeated button. The waiting page names the time too.

A browser can ask again ("Send a new link") without cancelling what it already asked for: its requests share one browser secret, each keeps its own 15-minute expiry, and approving any live one signs that browser in. Turning any down ends the attempt. Once approved elsewhere, the confirmation names the browser to go back to (`Head back to Chrome on macOS near Sydney`).

Every sign-in form shows it's busy once sent (the pressed button says what's happening) and ignores a second press, so a slow send isn't asked for twice.

## Continue with Google

When `MOOPA_AUTH_URL` and `MOOPA_AUTH_KEY` are set, the sign-in page also offers **Continue with Google**. It signs in the profile whose email is the person's verified Google address, under the same rule as an emailed link: a profile in this app that can sign in. A configured `SYSADMIN_EMAIL` gets their hub profile made or enabled, and in an app [anyone may join](#letting-anyone-join) a new person's profile is made, exactly as when they approve a link. Someone signed in to Google whose address has no account is told so. Google has proved they own the address, so saying so tells nobody else anything. They're then offered another Google account or an emailed link.

Google only sends people back to addresses registered on its client by hand, and has no API for that list. So every app shares one address: the Worker `config/init/cloudflare-google-signin-worker.js`, on its own hostname (`MOOPA_AUTH_URL`, e.g. `https://auth.example.com`).

1. The app keeps a one-use state in the session. It sends the browser to `<MOOPA_AUTH_URL>/google/start` with that state and its `BASE_URL` `/login/` address.
2. The Worker only serves addresses its `ALLOWED_RETURN_HOSTS` lists, plus `localhost`. It signs the person in with Google (authorisation code with PKCE).
3. It sends them back to `/login/?google=<assertion>`. The assertion carries their verified email, for this app's origin and that state, signed with `MOOPA_AUTH_KEY` (HMAC-SHA256), for two minutes.

The app checks the signature, origin, state and expiry before signing anyone in. It never trusts an email that came any other way. The sign-in is listed in Sign-in activity (`moo_signin_request.method = 'google'`) and stays signed in like an emailed link.

The Worker's settings are at the top of its file. The Google client's authorised redirect URI is the Worker's `/google/callback`.

### Continue with Google locally

A local run uses a development copy of the Worker, `https://auth-dev.moopa.app`. It signs localhost assertions with a published key, so a local run needs no setup and no secret:

```bash
MOOPA_AUTH_URL=https://auth-dev.moopa.app
MOOPA_AUTH_KEY=moopa-local-development-only
```

Anyone can sign with that key, so an app that trusted it could be signed in to as anyone. Only `APP_ENVIRONMENT=development` trusts it: anywhere else the app turns Continue with Google off and logs why. A hosted app gets its own key from its operator's infrastructure.

### Shared development sign-in

A development Worker can also serve private HTTPS apps. Set `ALLOWED_RETURN_HOSTS` to the trusted
development suffix (for example `.dev.example.com`), give the Worker and those apps a dedicated private
`MOOPA_AUTH_KEY`, and set the Worker's `LOCALHOST_ASSERTION_KEY` to the published development key.
Only assertions returned to `localhost`, `*.localhost` and `127.0.0.1` use the latter. The Worker signs
its cookie and every other assertion with the private key. Every app with that key must be trusted.

**Upgrading** is optional. Deploy the updated Worker before enabling this binding. Without it, all
assertions still use `MOOPA_AUTH_KEY`. Existing localhost apps need no changes. A key rotation invalidates
in-progress sign-ins, so start those again.

## A project's routes

The app's `/login/` route hands its `get` and `post` to Moopa, and `/login/logout/` signs out:

```cfml
<!--- code/apps/hub/routes/login/index.cfc --->
<cfcomponent key="…" open_to="public">
    <cffunction name="get"><cfreturn application.lib.signin.get() /></cffunction>
    <cffunction name="post"><cfreturn application.lib.signin.post() /></cffunction>
</cfcomponent>

<!--- code/apps/hub/routes/login/logout.cfc --->
<cfcomponent key="…" open_to="public">
    <cffunction name="get"><cfset application.lib.signin.logout() /></cffunction>
    <cffunction name="post"><cfset application.lib.signin.logout() /></cffunction>
</cfcomponent>
```

Everything else (the emailed link, the approve page, the waiting page's polling) goes through those two handlers on `/login/`.

## Configuration

| Variable | |
| --- | --- |
| `BASE_URL` | The app's address. The emailed link is built on it, never on the request's `Host` header, which the person asking controls. Required. A project that serves several apps from one runtime sets each app's address in `application.app_base_urls` (keyed by app name, from its own configuration, never from the request): sign-in for an app is then built on that app's address, and `BASE_URL` is used only for an app the struct does not name. |
| `SYSADMIN_EMAIL` | The hub's sysadmins. One without a usable hub profile still gets the link; approving it creates their profile, or enables it, so a new project's first sign-in needs no setup. Nothing changes until the link is approved. |
| `TRUSTED_PROXY` | `cloudflare` (or `digitalocean`) when every request reaches the app through that proxy, which then sets the client headers itself. Only then does sign-in use its client address (for the per-IP limit) and, for Cloudflare with visitor location headers on, show roughly where a request came from. Unset: the connection's address and no location, as a client can send any header. |
| Email | Sent with `lib/email.cfc` ([email.md](email.md)). Outside production every message goes to `SYSADMIN_EMAIL`. |
| `MOOPA_AUTH_URL`, `MOOPA_AUTH_KEY` | The Google sign-in Worker's address and the key it signs with ([Continue with Google](#continue-with-google)). Both set: the sign-in page offers Google. Locally, the development Worker's ([Continue with Google locally](#continue-with-google-locally)). |
| `APP_ENVIRONMENT=development` | The waiting page also shows the link, so a local stack signs in without email. |

## How it holds up

- **Opening the link changes nothing.** Only the Approve button (a POST) approves, so mail scanners that open links can't sign anyone in.
- **The asking browser is bound to its request** by a secret kept in its session; the emailed link carries a second secret. Only SHA-256 hashes of both are stored.
- **One use, 15 minutes.** A request is approved or turned down once, signs in once, and is over after 15 minutes.
- **Nothing says whether an email has an account.** An unknown address waits like any other; no email is sent (unless the app [lets anyone join](#letting-anyone-join)). An email that fails to send is logged and looks the same.
- **At most 5 requests per email address and 20 per IP address in 15 minutes.**
- **Signing out ends the stay-signed-in device too**, and gives the browser a new session. A request still running in the old one (a page's background fetch) saves its copy of the session as it ends, still signed in. So the session gets its new id first and is cleared after: a copy saved before that is cleared with it, and one saved later goes to the old id, which no browser holds. `bash scripts/test_signout.sh`, from Moopa's root, checks it with throwaway containers (it needs Docker).
- **A stay ends at its expiry, to the second.** Returning on a device after its stay has run out signs nobody in: the device and its cookie are removed and the person signs in again. Signing in from the cookie and the once-a-minute check of an open session make the same test (`expiration > now()`, by the database's clock).
- **A stay is not extended by default.** It lasts its days (30, or [the project's](#how-long-a-stay-lasts)) from the sign-in that made it; using the app does not renew it. A project whose people should stay signed in while they keep coming back sets `this.moopa_stay_signed_in_renews = true` in its `Application.cfc`: then each time the device signs the browser back in, its stay starts again from then, for its full length, once that sign-in has succeeded (a profile that can no longer sign in doesn't keep its device alive). Only a session starting from the device writes (once per sign-in, never per request), and the device keeps its id. Any value but `true` or `false` stops the app starting (`moopa.config.invalidStaySignedInRenews`).
- **A device cookie that names no device is cleared.** A device signed out elsewhere or pruned leaves its cookie behind on that browser; the next request there removes it.

A request someone else started still needs the account owner to approve it: the approve page shows the device, roughly where it is (with `TRUSTED_PROXY=cloudflare` and Cloudflare's visitor location headers on) and when it asked, so a request that isn't theirs stands out.

## How long a stay lasts

A stay lasts 30 days. A project sets its own length with `this.moopa_stay_signed_in_days` in its `Application.cfc`: a whole number of days from 1 to 400 (browsers keep a cookie at most 400 days). Anything else stops the app starting (`moopa.config.invalidStaySignedInDays`). With `this.moopa_stay_signed_in_renews = true`, the stay starts again each time the device signs the browser back in, so someone who keeps coming back within that many days stays signed in.

Both settings belong to the app. A project that serves several apps from one `Application.cfc` sets them for the app the request is for, so a shop can keep people signed in for 90 days, renewed, while its hub keeps 30 days, not renewed:

```cfml
<cfif this.moopa_app_name EQ "www">
    <cfset this.moopa_stay_signed_in_days = 90 />
    <cfset this.moopa_stay_signed_in_renews = true />
</cfif>
```

A device keeps the expiry it was given: changing the setting applies to sign-ins (and renewals) from then on.

## Letting anyone join

By default only a profile that already exists can sign in (and the hub's configured sysadmins, whose profile is made on their first approval). An app anyone may join, such as a shop, sets `this.moopa_signin_creates_profiles = true` in its `Application.cfc`. Any other value but `false` stops the app starting (`moopa.config.invalidSigninCreatesProfiles`). Then signing in and signing up are one step:

- **An email with no profile in this app gets the link too.** The asking page looks the same as for anyone else.
- **Approving the link makes the profile** in this app (or approves into the one another link or Google made meanwhile), able to sign in, named by its email until the person gives a name. Holding the link shows they own the mailbox; opening it makes nothing. A request never approved makes nothing, so typing someone else's address leaves no profile behind.
- **Continue with Google makes the profile** for an address with none that Google answers for now: a Gmail address, or one in the Google Workspace domain the sign-in names. Google marks other addresses verified once, which may have been long ago by someone who no longer has them, so those join with an emailed link (Google's own advice: trust its email for a new account only then). The profile is named by the Google account.
- **A profile switched off stays off.** An email whose profile in this app can't sign in gets no link and isn't made a new one.
- **Only this app.** A profile made in the shop can't sign in to the hub, which keeps its own profiles. Someone with both has a profile in each, with the same email.

The limits are the same as for any sign-in: at most 5 requests per email address and 20 per IP address in 15 minutes.

## The stay-signed-in device

A stay is a row in `moo_profile_extended_session` (a random device id, the profile, an expiry, and the browser and place it signed in from) and a `deviceid` cookie holding that id. `lib/signin_device.cfc` (`application.lib.signin_device`) is the only code that makes, reads or removes either:

| Method | What it does |
|---|---|
| `issue(profile_id, place)` | Makes a device and gives this browser its cookie. Returns the device id, which the session keeps. |
| `resume()` | The live device this browser's cookie names, as `{ profile_id, device_id }`, or an empty struct. An expired or missing device is removed and its cookie cleared. |
| `renew(device_id)` | Starts a live device's stay again, row and cookie. `application.cfc` calls it after a device signs the browser back in, with `this.moopa_stay_signed_in_renews`. |
| `forget()` | Ends this browser's stay: removes its device and clears the cookie. |
| `clearCookie()` | Clears the cookie, for a session whose device is already gone. |
| `isLive(device_id)` | Whether the device exists and hasn't expired. |
| `belongsTo(device_id, profile_id)` | Whether the device is that profile's. |
| `devicesFor(profile_id)` | The profile's live devices, for Sign-in activity. |
| `signOut(id, profile_id)`, `signOutOthers(profile_id, keep_device_id)` | Remove one device, or all but one. |
| `prune()` | Removes every expired device. |

`application.cfc` owns the session's side: it signs a browser back in from `resume()`, and checks at most once a minute that an open session's device `isLive()`. A project that signs people out its own way calls `application.lib.signin_device.forget()` rather than deleting the row or writing the cookie itself.

## Inviting someone

System → Profiles → a profile that can sign in → **Invite** gives a message to send: the sign-in address and their email. There is nothing else to share. It doesn't say how they'll sign in, because a project's `/login/` may not be Moopa's: one that signs people in another way (a company's single sign-on, say) gets an invite that is still true.

## Sign-in activity

**Sign-in activity** in the profile menu (`/account/signins`, `routes/account/signins.cfc`) shows the signed-in person:

- **Their signed-in devices:** each stay, with the device and place it signed in from (`moo_profile_extended_session.user_agent` and `place`). Each can be signed out, or all but this one at once. A device signed out here loses its stay, and its open session ends within a minute: `application.cfc` checks, at most once a minute, that the session's device still exists.
- **Their sign-ins of the last 90 days:** when, the device and place it was asked from, the result (signed in, approved but not continued, turned down, expired or waiting), and the device that approved it, or "Google account" for Continue with Google.

A sysadmin can see anyone's with `?profile=<id>`, which System › Profiles links to from each profile. Anyone else asking for another profile sees their own. Sign-in requests older than 90 days, and expired device stays, are deleted when a new request is made, so no scheduler is needed.

These columns must exist before this code runs, because each sign-in saves them:

```sql
ALTER TABLE moo_profile_extended_session ADD COLUMN IF NOT EXISTS user_agent text, ADD COLUMN IF NOT EXISTS place varchar(255);
ALTER TABLE moo_signin_request ADD COLUMN IF NOT EXISTS method varchar;
```
