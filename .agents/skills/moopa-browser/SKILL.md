---
name: moopa-browser
description: Verify a Moopa user interaction in a real browser, including Alpine dialogs, inline refusals, saves and responsive layouts. Use when the behaviour depends on rendered markup or browser events.
---

# Check a Moopa interaction

Choose the role, starting record and visible result from the requirement. For a rule that only changes stored data or permissions, use the real endpoint and SQL instead.

For automated UI verification, start on the actual route with `verify look`. Keep the same configured
session for the interaction and its evidence. If blocked, identify the missing prerequisite and leave
the affected outcome unverified. Do not switch to a reconstructed page to claim a pass.

Existing tests and simulations can supplement this check, for example to hold an upload or force
a storage failure. Report what was simulated separately. Do not build a second app shell or login flow.

## Reach the right page

Follow the project's verification guide and operator rules. For synthetic writes, use only the isolated stack. Find the actor in `config/verification.json` and the starting record in the project fixture. Confirm the working tree and identity by checking a protected result the actor should see.

- **Requested live review in T3 Code** — use its native preview tools on the authorised frontend. Keep the app hostname and port. Use the development sign-in flow in the page. Never copy a sign-in URL, cookie or token into messages or commands.
- **Authorised automated check** — from the project root, use the [verification CLI](../../../docs/verification-cli.md). Substitute the project's route and actor. Use separate sessions for different actors.

```sh
./code/moopa/scripts/verify up
./code/moopa/scripts/verify look /orders/ --as buyer
```

Set `BROWSER` to the settings file `look` prints after `--config`. Every command needs it: without it, `agent-browser` starts again signed out and without the stack's limits. Inspect the interactive snapshot, click the visible control by its current reference, then take a new snapshot after the page changes. For example, if Edit is currently @e4:

```sh
agent-browser --config "$BROWSER" snapshot -i
agent-browser --config "$BROWSER" click @e4
agent-browser --config "$BROWSER" snapshot -i
```

Stay on the isolated app. A successful page load covers only the initial page.

## Prove the interaction

- Wait for the expected result with a timeout. For a dialog, confirm it is open and visible for the intended record and use a field inside it. Calling an Alpine handler directly or reading hidden text skips the part that can break.
- For a save, enter a distinct value, submit and reopen the same record after reload. For an inline refusal, check one explanation in the dialog, edits preserved and no duplicate toast. For a deliberate marked 409, start a fresh visit, submit once and add `--expect-refusal save` to `look --current` with the actual endpoint name.
- When recovery changes, reproduce the failure and use the visible recovery control. If a retry can change what appears, hold the response long enough to observe the pending state. Check the result on success and repeated failure, including what must stay unchanged. Report any state you could not exercise.
- Check page and console errors and unexpected request failures **after** the action. An unexpected login, timeout or wrong identity leaves the action unverified.
- If a background action can change a record while a confirmation is open, let it finish and reread the message.

## Inspect visual changes

Inspect the affected viewport. Include narrow and wide views when the layout could behave differently. For an edited breakpoint, check just below and above it. Use `--width` on a fresh visit. Scroll the affected area into view. Run `./code/moopa/scripts/verify look --current --as buyer` with the actual actor and app for the relevant state. Compare before and after when checking for movement. Wait for the intended state yourself. Open and inspect the images. A snapshot of the control names cannot show clipping or alignment.

Find the same record again after reordering. Compare labels, neighbouring controls and tap targets relative to their card or dialog. Measure suspected movement before changing CSS. Intentional overlap or movement is normal in menus, overlays and sorted lists.

If relevant assets are unverified, check the actual glyphs and fonts on an authorised private HTTPS frontend with synthetic data where available. Otherwise report the gap. Keep the verifier isolated. A substitute glyph cannot prove the configured icon fits. Keep screenshots private and distinguish simulated widths from physical devices.

Report the route, actor, action, observed result and any gap. Follow the operator's rules for retaining the stack.
