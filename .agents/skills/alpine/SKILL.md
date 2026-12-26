---
name: alpine
description: Wire Alpine state, dialogs, filters, async actions and request failures on Moopa pages.
---

# Alpine on Moopa pages

Read the route and its layout first. The framework implementation is in
`code/moopa/static/moopa.js`. Check whether the project replaces `req()` or
provides its own error handling. See `moopa-components` for reusable pickers,
uploads and fields and `moopa-routes` for endpoint and access rules.

## State and scope

- Give each section one owner for its state. Register named factories on
  `alpine:init` before Alpine starts. Initialise fields read during first render
  and use a stable record ID as the key for each row.
- Put a dialog in the scope that opens it. Check the rendered HTML for a closing
  tag that ends `x-data` too early. An `x-ref` below `template x-if` disappears
  with its element. Keep the dialog mounted or wait for `$nextTick` after insertion.
- Use `x-show` with `x-cloak` to preserve child state. Use `x-if` when removing
  that state is intended. Reset drafts, previous search results, selection and
  error text when opening a new record. Edit a copy so cancelling leaves the row intact.

## Requests and feedback

The default `req` sends a POST for a JSON object body and a GET without one.
Use a body for writes. Prevent duplicate submits and release the busy state even
on failure. Keep the draft on refusal. For example, with the default error toast:

```js
async save() {
    if (this.busy) return
    this.busy = true
    try {
        await req({ endpoint: 'save', body: this.draft })
    } catch {
        return
    } finally {
        this.busy = false
    }
    this.$refs.editor.close()
    await this.load()
}
```

A failed refresh after a successful write must not invite a second submission.
For a dialog that shows refusals inline, pass `handlesRefusals: true` to the default
`req()` and bind `reqError(error)` as text in the catch path. Leave `toastOnError`
enabled so network, server and sign-in failures still get normal feedback. For optimistic
changes, restore the previous value on failure. Ignore stale search responses.

## Filters

Use the page helpers `loadFilters(defaults)`, `saveFilters(filters)` and
`clearFilters()` for tab-local, route-specific state. Reset pagination when
filters change. If a search input uses debounced input inside a parent change
handler, use `@change.stop` to avoid loading twice. Check keyboard selection,
a refused save and reopening on a different record when those behaviours change.
