---
name: design-foundations
description: Compose Moopa screens with layout, spacing, typography, cards, alerts and empty states from the shared design system.
---

# Screen composition

Read `code/moopa/docs/design.md` and the project's design guidance. Check the
nearest comparable route and any app theme. Use the framework's existing classes,
tokens and components. Keep app-specific token overrides in the theme stylesheet.
Avoid utility classes, literal colours and a separate CSS build.

- Put the page title and primary actions in the header. Place filters before or
  beside the results. Let the table or form be the main content surface.
- Give each card one purpose. Use headings, rows, spacing or a divider within it.
  Avoid nested cards and wrappers used solely to add padding.
- Distinguish loading, no records, no matches and failed requests. Offer a useful
  next step such as clearing filters. Show blocking errors near the affected
  action with a short title and an explanation that reveals no credentials.
- Use `moopa-components` for form and list behaviour and `icons` for labelled
  controls. Check narrow layouts, keyboard focus and long labels when relevant.
