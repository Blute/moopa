---
name: moopa-browser
description: Verify a Moopa user interaction in a real browser, including Alpine dialogs, inline refusals, saves and responsive layouts. Use when the behaviour depends on rendered markup or browser events.
---

# Check a Moopa interaction

Choose the role, starting record and visible result from the requirement. For a rule that only changes stored data or permissions, use the real endpoint and SQL instead.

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
- For a save, enter a distinct value, submit and reopen the same record after reload. For an inline refusal, check one explanation in the dialog, edits preserved and no duplicate toast.
- When recovery changes, reproduce the failure and use the visible recovery control. If a retry can change what appears, hold the response long enough to observe the pending state. Check the result on success and repeated failure, including what must stay unchanged. Report any state you could not exercise.
- Check page and console errors and unexpected request failures **after** the action. An unexpected login, timeout or wrong identity leaves the action unverified.
- Use screenshots for visual questions. Check the affected width and the actual scrolling area. Describe simulated widths separately from physical device checks. Keep captures free of sensitive data.

Report the actor, action, observed result and any gap. Follow the operator's rules for retaining the stack.
