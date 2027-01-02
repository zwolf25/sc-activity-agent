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

## Audit 2026-12-31 round 10 (agent 0.38.0)

Method: grep counts, then a scratch console from a copy of SB2 data. A script loaded the 11 pages (Dashboard, Stage, Behavior, Locations, Connections, Errors, Audit, Setup, Settings, Alerts, System) in a 390 px iframe in light and dark mode and measured `scrollWidth` and every control under 24 px. Connections, Locations and Stage were looked at in light mode at desktop width.

Counts, unchanged from round 9: six font sizes (11, 12, 13, 14, 18, 26 px), one inline `style=` (Demo cleanup), no `<a><button>` nesting, no undefined classes, 15 `aria-label` in templates (was 6 at round 5). Every hex color sits in the two token blocks at the top of `app.css` (the one template hit is an HTML entity); round 9's 27 was a different counting method, not a drift.

| Finding | Where it went |
|---|---|
| No horizontal overflow on any of the 11 pages at 390 px, light or dark (`scrollWidth` 386). | No change. |
| Connections, Locations and Stage in light mode: contrast, spacing and table look consistent with the rest; the new pager on Dashboard matches the Audit pager. | No change. |
| Small tap targets (under 24 px high): WO-number links, the WO external-link icon, Setup "Open", the attention panel links and Hide button, Stage "Back to the dashboard", one Connections icon button. Mouse use is fine; touch use on a phone is fiddly. | Backlog B-164 (S to M): one CSS rule giving inline links and small buttons a larger hit area on narrow screens, then re-measure. |
| Dashboard pager looked different from the Audit and Activity pagers (B-139). | Shipped in 0.38.0: same Page N of M look and Previous/Next buttons. The Dashboard still reloads per page by design (hundreds of rows). |

Not looked at this round: Audit and Errors in light mode by eye (measured only), and touch behavior on a real phone.

## Audit 2026-12-31 round 9 (agent 0.37.0)

Method: the new Dashboard panel in the browser on a scratch copy of SB2 data (dark mode at 1568 px, light mode and a 390 px iframe), a real Tab walk of Behavior, and a script over Behavior, Settings, Alerts and System that lists every control without an accessible name. Counts: unchanged apart from the new `.attn` and `.gaps` rules (no new font size, hex color or inline style).

| Finding | Where it went |
|---|---|
| The Dashboard alert area was busy: pill strip, network banner, pause banner, one banner per offline gap and a "Dismiss all" row. | Shipped in 0.37.0 (B-152): one Needs attention card, three rows and "N more", gap notices as one collapsed line. Three mockups compared; Zac chose the single card. No horizontal scroll at 390 px; rows wrap with the link under the sentence. |
| 39 sliders on Behavior and the checkboxes in the Settings rows had no accessible name. | Shipped (B-143): `ui.js` names each control after its row title. 0 of 49 Behavior controls unnamed afterwards. Needs JavaScript; a server-side label would be sturdier if a screen-reader user reports a gap. |
| Telegram token field had only a placeholder. | Shipped: `aria-label`. |
| Tab walk on Behavior: focus outline 2 px, visible, scrolls into view, order follows the page. | No change. |

Not looked at this round: Connections, Locations, Audit and Stage in light mode.

## Audit 2026-12-27 round 5 (agent 0.34.0)

Method: grep counts, then the Behavior page in the browser on a scratch SB2 instance (dark mode, 1913 px wide, and a 390 px iframe). Other pages were not looked at this round; B-142 (dark mode and phone width page by page) stays open, and Dashboard, Settings, Connections, Locations, Errors and Audit are due a look next release.

Counts, unchanged from round 4: six font sizes (11, 12, 13, 14, 18, 26 px), one inline `style=` (Demo cleanup), 27 hex colors in the CSS (all tokens), no `<a><button>` nesting, 6 `aria-label`. The two undefined classes found in round 4 (`dc`, `grpform`) are no longer in the templates.

| Finding | Where it went |
|---|---|
| Activity days wrapped to three rows (3, 2, 2 checkboxes) in the 180 px slider column. | Shipped in 0.34.0 (B-158): the group is a 4-column grid spanning the slider and spacer columns, two rows. Measured fine at 1913 px (dark) and 390 px, no horizontal scroll. The empty spacer `<span>` in that row was removed. |
| Dashboard week table gained rows (creates up to 13 days out) in the same look as pending steps. | Shipped in 0.34.0 (B-160). By decision no new pill or hide box: the WO column is empty and Context says "Trade and issue are picked at creation". The Status column stays on Next week although every row there is `pending`, for consistency with This week. |
| Browsers keep the old `app.css` across a restart, so a CSS fix can look unshipped until a hard reload. | Noted only; the console serves `app.css` without a version query. Not worth a change for a local tool. |

### Still in the backlog

B-139, B-142, B-143, B-146, B-152, B-157.

## Audit 2026-12-25 round 4 (agent 0.33.0, backlog review)

Method: grep counts only over `static/app.css` and the templates. No browser pass this round; B-142 (dark mode and phone width, page by page) is still the open "needs eyes" item.

Counts: six font sizes (11, 12, 13, 14, 18, 26 px), one inline `style=` (Demo cleanup), no hex colors in templates, no `<a><button>` nesting, 6 `aria-label`, 2 `role=progressbar`, 0 table captions, no skip link, 2 `confirm()` dialogs (base, Errors).

| Finding | Where it went |
|---|---|
| Behavior page rows wrap hints to four to six lines; `select` arrows touch the right edge (Zac, 12-23). | B-149, rank 1 |
| Two template classes have no CSS rule: `dc` (Demo cleanup) and `grpform` (Locations). | B-146 |
| No table captions and no skip link; remaining terse buttons lack `aria-label`. Progress bars now carry a role. | B-143 (captions and skip link picked for the next UI release) |
| Leaving Behavior or Settings with unsaved edits drops them silently. | B-157 |
| State is spread over banners, the nav badge and the Errors page. | B-152 |

### Shipped in 0.33.1 (B-149, B-146, part of B-143)

Looked at Behavior in dark mode at 1280 px before and after (page height 5349 px to 3439 px) and at the Settings Work tab; chevrons checked on the Activity hours selects. Light mode and phone width were not looked at again (B-142).

Decisions: `tog`, `chk` and `.sl.set` stay three styles (inline filter, stacked confirm gate, settings row); merging would change font size and alignment for no user gain.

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

## Audit 2026-12-18 round 2 (agent 0.31.1)

Method: grep counts over `static/app.css` and the templates, plus a browser check of Connections on a scratch SB2 instance. Picked the CSS and template-only items from the backlog; nothing here changes behavior.

### Shipped in 0.31.1 (B-140, B-141, part of B-137)

| Finding | Fix |
|---|---|
| `var(--bad,#b42318)` and `var(--good,#1a7f37)` carried fallback colors that disagree with the tokens. | Fallbacks removed; the tokens are the only source. |
| `.note` and `.banner.warn` were two copies of the same warning box (8 uses of `.note`). | All use `banner warn`; `.note` rule deleted. |
| Eight inline styles (`justify-content:flex-start`, an `<hr>`, the version label, the Demo cleanup column, the audit checkbox, the setup textarea width). | Classes `start`, `wrapf`, `nowrap`, `col`, `full`, `ver`, `sep`. One inline style stays on purpose: the progress bar width is data. |
| Nav pages had no page title, only card labels. | One `h2` with the nav name at the top of each nav page. |

Found by the browser and contrast pass, fixed in the same release:

| Finding | Fix |
|---|---|
| Setup, Connections and Audit scrolled the whole page sideways at 390 px (tables have `min-width:560px` with no scroll container). | At 720 px and below, `.card` scrolls sideways inside itself. |
| Settings showed a card label "Settings" under the page title "Settings". | Card label removed; the Save hint stays. |
| White text on `--bad` in dark mode (Kill button, PROD tag, nav badge) measured 2.3:1. | Text uses `--accent-fg`, which is white in light mode and near-black in dark mode (6.7:1 dark, 6.5:1 light). |
| 39 range sliders on Behavior were about 16 px tall, under the 24 px WCAG 2.2 minimum target size (B-147). | At 720 px and below, sliders are 28 px tall. Desktop is unchanged. |
| Green pill in light mode measured 4.4:1. | `--good` darkened to `#17703f`. |

Measured and fine: body, muted, accent, warn and bad pill text are all 4.6:1 or better in both themes.

### Still in the backlog

B-136, B-137 (card headings), B-138, B-139, B-142, B-143.

## Audit 2026-12-23 round 3 (agent 0.32.0)

Method: grep counts over `static/app.css` and the templates, then a browser look at every page in light mode at 1280 px, a phone-width check (390 px iframes, because Chrome would not resize below 500 px) of every page, and contrast ratios computed from the CSS tokens in both themes. Dark mode was measured, not looked at. Dark mode was looked at on Settings, Behavior, Audit and Setup (fine). Not done: B-142 (dark mode on Dashboard and the sub-pages). After the fixes below, scrollWidth at 390 px is 386 on Setup, Connections, Audit, Behavior, Settings, Locations, Cleanup and Errors.

Counts: six font sizes (11, 12, 13, 14, 18, 26 px), one inline `style=` left (Demo cleanup), 27 distinct hex colors in the CSS (all tokens), no `<a><button>` nesting, one `h2` per page. Unchanged from round 2 apart from the items below.

### Shipped in 0.32.0 (B-136, B-137, B-138)

| Finding | Fix |
|---|---|
| `app.css` named IBM Plex Sans and Mono but nothing loaded them, so every page used the system font. | Names dropped; the system stack is on purpose (no 300 KB bundle). |
| Setup had three `h2` card titles. | The first stays the page title; "Check setup" and "Check-in permission" are `h3`. Rule now: one `h2` per page, other card headings `h3`, `h4` only for groups inside a card (Settings alerts, release notes). |
| Dashboard hide boxes apply on tick; Settings and Behavior wait for Save, with no hint either way. | Behavior and Settings say "Changes take effect when you press Save"; the Dashboard says "Applies as you tick". Auto-save was not chosen: it changes behavior. |

### Still in the backlog

B-139, B-142, B-143 (accessibility pass: aria-labels, progressbar roles, skip link; deferred to a later release on purpose), B-146 (checkbox label styles by role). Also not done: link color on Setup uses the browser default, and the "Not confirmed yet" pill wraps (added to B-146).


## Round 6 (0.34.1, 2026-12-27)

No UI change except one line of copy: the note under the Dashboard week table now matches the next-week listing (0.34.0). Grep counts unchanged; no new page looked at.


## Round 7 (0.34.2, 2026-12-30)

Counts (grep over `app.css` and templates): unchanged; one `h2` per page, no `<a><button>` nesting. Looked at the source of the pages touched; no browser look this round (Errors and Dashboard markup only gained attributes).

### Shipped in 0.34.2 (B-143, part)

| Finding | Fix |
|---|---|
| Terse buttons read as "Dismiss", "Clear", "Previous", "Next", "Retry" with no object for a screen reader. | `aria-label` names the object: Dismiss notice (with its text), Clear work order creation errors, Previous/Next page (server pager says "of steps", browser pager says "page"), Retry/Skip (all) with the step kind. Visible text is unchanged and each label starts with it. |

### Still in the backlog

B-143 (keyboard walk of Behavior and Settings, needs a browser), B-139, B-142.


## Round 8 (after 0.34.2, 2026-12-31)

First full browser look since round 4. Scratch console over a copy of the SB2 data. Counts (grep): 6 font sizes, 27 hex colors, all `:root` tokens, none in templates, 1 inline `style=` (`demo_cleanup.html`), no `<a><button>` nesting, one `h2` per page, 12 `aria-label`s.

Looked at in light mode at desktop width: Dashboard, Behavior, Locations, Connections, Errors, Settings (Work, System, Alerts, Audit log, Cleanup). Dark mode (`data-theme="dark"`): Alerts, plus the five phone frames below. Phone width (390 px frames): Dashboard, Behavior, Errors, Settings, Connections. Not looked at: setup, reset, restore, updating, demo_cleanup, stage (rarely seen).

Consistent: card and table styling, header and tab styling, banner colors, button classes and spacing match across pages. Dark mode has readable banners, pills and inputs, no light-only colors. B-162 and B-163 shipped in 0.35.0 with B-157; the Dashboard tiles fix (B-142) ships next.

### Found

| Finding | Backlog |
|---|---|
| Phone: the left nav becomes a scrolling row, and Errors and Settings sit off-screen with no hint that it scrolls. | B-162, shipped: nav wraps |
| Phone: the Errors table scrolls sideways inside its card, so Retry, Skip and Close out are off-screen. | B-163, shipped: the Errors table stacks under 720 px (`table.cards`; `.stack` already means the stacked bar) |
| Phone: Dashboard stat tiles stack one per row, so the first table is several screens down. | B-142, shipped next: `.grid3` two across at 720 px and below |

### Still in the backlog

B-143 (keyboard walk), B-139.



## Round 9 (0.39.0, 2026-01-01)

Requested by Zac as a sweep, so the lenses were his: dates, control height, WO links, one-line labels, search. Counts (grep): 6 font sizes, inline `style=` unchanged, no `<a><button>` nesting. Looked at Connections, Dashboard and Locations on a scratch console in dark mode at desktop width. Errors, Settings > System and Behavior were checked from source and tests only; look at them in the browser next round.

### Found and shipped

| Finding | Fix |
|---|---|
| Dates were 24-hour ("Fri Jan 02, 21:04"), the Dashboard range and offline-gap days used other shapes, alerts and CLI used a third. | `timefmt.py`: one 12-hour am/pm format everywhere, including Behavior hours, Demo cleanup windows, alert text and CLI output. |
| Button, text field and select heights differed (`.sm` buttons were shorter than the search box beside them). | `--ctl` height on all controls; `.fl` and `.find` layouts align the button to the field. |
| WO number underlined on Stage and Errors (linked to the audit log, read as a ServiceChannel link). | Number is plain text, the arrow opens ServiceChannel. Errors keeps one "Audit log" link per row. |
| Connections wrapped Permissions, Dashboard and the Subscriber ID blurb onto several lines. | One line per cell with `.cut` (ellipsis plus title); limits and issue list moved into the tooltip; Refused became a pill. |
| Dashboard tiles uneven; Status column always "pending" when done and skipped are hidden; two hide boxes. | Tiles 4 across by 3 rows; one box; Status column dropped when it is ticked. |
| No search on Dashboard, Errors; Locations search narrow and exact-match only. | Fuzzy search on all three. |
| Paste-to-add label and hint mushed together, box overlapping the button; Refresh now loose under the text. | Label, hint, box and button stack; Refresh now sits in the section header. |
| Test instance under Connections; Backups in KB; Factory reset was a solid red bold button. | Moved to Settings > System; MB; quiet red outline "Reset..." button. |
| Add connection and Add user were inline forms that pushed tables down; buttons mixed blue, plain and red without a rule; Settings footers and card actions sat in different places. | Both are modal `<dialog>`s; one button system (primary, plain, `danger`, `kill`) documented in `app.css`; `.foot` and `.actions` place Save bottom right and card actions top right; fixed-column users tables. |

### Backlog

B-165 (phone check of the new Connections layout, the users table still scrolls sideways under about 900 px), B-166 (same Search pattern on Audit log and Cleanup tables, which filter only by their own box).

## Round 10 (0.39.2, 2027-01-01)

Shipped B-164, B-165, B-166. Measured at 390 px in iframes on a scratch instance: no page-level sideways scroll on Connections, Dashboard, Audit log or Cleanup (page width 386 px); the users table scrolls inside its card. Tap targets under 28 px: only the screen-reader skip link and one inline banner link remain, both fine. Audit log and Cleanup got the fuzzy search box. The window could not be resized below 606 px, so this was not a real phone; a real-device look is still worth one pass.
