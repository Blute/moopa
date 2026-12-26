---
name: icons
description: Choose Font Awesome icons supported by the configured Moopa theme and use them in accessible controls and navigation.
---

# Icons — Font Awesome

Every page loads Font Awesome, and `application.lib.system.stylesheets()` puts it in each page's `<head>`, the System
pages included. No build step. Which set it is comes from `moopa.json`:

- **No `"icons"`** (the starter's default): Moopa's own Font Awesome Free, with the solid, regular and brands styles.
- **`"icons": "https://kit.fontawesome.com/<kit>.css"`**: that kit, such as an operator's Font Awesome Pro kit, with
  every style it includes. `npm run moopa -- sync` writes it into `code/www/Application.cfc`
  (`application.moopa_theme.icons`); don't edit that file.

Check `moopa.json` before using a style: a Pro style without a Pro kit renders nothing.

For a restricted kit, check new hostnames in a browser. Confirm the stylesheet and font
requests succeed and a known kit-only icon renders. The HTML link alone proves only configuration.

## Markup

```html
<!-- An icon beside a label: the label carries the meaning -->
<a class="btn btn-primary" href="/orders/new"><i class="fa-solid fa-plus"></i> New order</a>

<!-- An icon on its own: give the control a name -->
<button type="button" class="btn btn-icon" aria-label="Delete"><i class="fa-solid fa-trash"></i></button>

<!-- Spinning -->
<i class="fa-solid fa-spinner fa-spin"></i>
```

- `fa-solid` is the default style, as on Moopa's own pages, and is in every set. `fa-regular` is in Free for a
  smaller set of icons. The other styles (`fa-light`, `fa-thin`, `fa-duotone`, `fa-sharp`…) need a Pro kit. Use one
  style consistently within a screen.
- Brand logos use `fa-brands`.
- Size with Font Awesome's classes (`fa-sm`, `fa-lg`, `fa-2x`) or the surrounding text size; never a pixel size.
- Colour comes from the surrounding text or a Moopa class (`muted`, `text-danger`…), never a colour literal.

## Navs

A nav item's `icon` (`code/apps/{app}/navs/*.json`) is a Font Awesome class list:

```json
[{ "icon": "fa-solid fa-house", "title": "Home", "route": "/" }]
```

Moopa's shell shows sidebar icons solid whatever style is written (`application.lib.system.solidIcon()`).

## A kit

A kit only serves the domains listed in its settings on fontawesome.com. A project's production domain must be added
there, or its icons won't load on it.
