# UI and UX audit

Repeated at every release (see the `sc-activity-agent-release` skill, step 1b). Each audit lists what was checked, what was found, what shipped in that release, and which findings went to the backlog. Newest audit first.

## How to audit

Check every page (Dashboard, Behavior, Locations, Connections, Audit log, Errors, Cleanup, Settings, plus Setup, Stage, Demo cleanup, Reset, Restore and Updating) against these lenses. Count with grep first; look at the page in a browser in light and dark mode and at phone width second.

1. Typography: font family actually loaded, the set of font sizes in `app.css`, heading levels per page, monospace use.
2. Color: every color comes from a `:root` token in `app.css`; no hex values in templates; status colors (good, warn, bad) mean the same everywhere; contrast in dark mode.
3. Buttons: one class per role (default, `primary`, `kill`, `sm`, `link`); links that look like buttons are `a.btn`, never `<a><button>`; destructive actions confirm.
4. Toggles and inputs: one label pattern per control kind; every input type styled the same; auto-submit versus Save button used consistently.
5. Tables and lists: paging style, empty states, column alignment, mobile overflow.
6. Page chrome: page `<title>`, heading hierarchy, nav state, banners.
7. Accessibility: focus ring, `aria-current`, roles, color never the only signal, keyboard order.
8. Dead or duplicated CSS and inline styles.

## Audit 2026-12-18 (agent 0.30.0, first audit)

Method: grep counts over `static/app.css` and all 15 templates, plus a browser check of Dashboard and Settings in light mode on a fresh SB2 instance. Dark mode, phone width and the pages that need data (Errors, Cleanup, Connections with users) were read from source only, not looked at.

### Shipped in the next release (B-135)

| Finding | Fix |
|---|---|
| `.muted` is used 24 times in templates and has no CSS rule, so the muted text is the normal text color. | Added `.muted{color:var(--muted)}`. |
| 13 places nest `<button>` inside `<a>` (invalid HTML, double tab stop, the click target is the button only). | New `a.btn` class that shares every button style (`primary`, `kill`, `sm`); the 13 links use it. |
| Errors page "Clear" uses `class="btn"`, which had no rule. | Now `class="sm"` like the other row buttons. |
| Every page has the same tab title. | Title is "<page> · SC Activity Agent". Setup, Reset, Restore and Updating keep the plain title (not in the nav). |
| Number and time inputs are unstyled (browser default) next to styled text, password and select inputs; Demo cleanup carried its own copy of the style. | One rule styles all five types; the Demo cleanup copy is removed. |
| Five inline `width:Nem` styles on number inputs. | `input.w5`, `input.w6`, `input.w7` classes. |
| Nine font sizes (11, 11.5, 12, 12.5, 13, 13.5, 14, 18, 26 px), three of them half-steps one step apart. | Merged to 11, 12, 13, 14, 18, 26 (11.5 to 11, 12.5 to 12, 13.5 to 14). |
| Nav has no marker of the current page for screen readers. | `aria-current="page"` on the active link. |

### Moved to the backlog

See B-136 to B-143 in `BACKLOG.md`.
