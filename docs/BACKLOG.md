# SC Activity Agent: enhancement backlog

Ordered list of enhancements after v1. The order is the priority: rank 1 is next. Anyone who changes this file keeps the order current.

## How to maintain this file
- Every item has an ID (`B-nn`, never reused), a size (S under 1 day, M 1-3 days, L 3-10 days, XL more), and a one-line reason.
- Rank by value to users first, then risk reduced, then size (small wins break ties). Re-rank whenever an item is added, finished or learned about.
- "Spike" means the API calls are not yet known. Run an SB2 spike and record it in `docs/api-notes.md` before building.
- Finished items move to **Done** with the release version. Dropped items move to **Dropped** with the reason.
- `sc-activity-agent-release` checks this file at every release.
- Source tags: **Zac** = idea from Zac, **Claude** = idea from Claude.

## Backlog (priority order)

| Rank | ID | Enhancement | Size | Why | Source |
|------|----|-------------|------|-----|--------|
| 1 | B-22 | Per-asset checklist questions. The rest of B-22 is built (v0.10.0) and verified. A checklist answered per asset (`DisplayForEachAsset` on the checklist, such as 2380 Asset Transfer) is now skipped whole, because the request field that names the asset is unknown. Spike 2026-12-14 (SB2): checklist 2380 is not attached to any trade or location, so it is never active on a WO and every answer returns 503 "active checklist ... not found". Needs a per-asset checklist attached to a trade at HQ-NYC in the ServiceChannel UI (no create API), then probe which field names the asset | S, spike | Required questions block submitting the checklist (engineering); a per-asset checklist cannot be answered today | Zac |
| 2 | B-57 | Production rollout check for v0.10.0 to v0.11.x. Zac has switched on checklists and photos in Prod. Left: look at one Prod WO each for checklist answers, before photo and after photo in ServiceChannel, and the update page, Activity days, week switch and the in-app update banner for the latest tag. Also check the B-25 paths once a rating slider is above 0: one rated WO, one reworked WO, and the Unsatisfactory stage on the Dashboard. Checked 2026-11-03 (read-only): Prod is on v0.14.2 after one update press; checklist answers and photos confirmed in ServiceChannel on WO 368314564 (DOORS, ZW123); WO 368232717 (General Maintenance) has no checklist because ZW123 has none for that trade, so nothing was answered, as intended. Still open: a before or after photo from a creator-made WO (`photo_before` is 10% on Prod, none rolled yet), the B-25 paths, and a WO created with an asset (`asset_on_create` is 30% on Prod; none of the 4 creator-made WOs since 11-02 had a matching seeded asset type). Update 2026-11-12: the B-25 rated and Unsatisfactory paths have now run on Prod (two WOs moved to Unsatisfactory on 2026-11-11, seen by Zac), so that part is covered; the new wording is in 0.20.14. Ask Zac before touching Prod | S | Four releases of new write paths have only run on SB2. Prod is where a mistake is visible to real users | Claude |
| 3 | B-105 | Verify the Seed button with a real seed: 0.20.13 shipped after a read-only SB2 wiring check only. Run it on a new or emptied SB2 location, check the assets in ServiceChannel, the progress and error banners and Retry, then note the result in `docs/api-notes.md`. Do the Prod run on the next new location. Waiting (Zac 2026-12-02): no location with unseeded assets right now; do it when a location is added | S | A write path to Production shipped with no live run | Claude |
| 4 | B-94 | Remainder: (a) the "refrigerant used" path and leak events: the SB2 test asset now has a charge, but `bulkPartUsage` returns "Subscriber does not have Parts Usage access" (account setting, needs Jim or an admin); (b) the check-in certificate gate: not enforced on SB2 even with a charged asset, so do not build it until the error can be seen (Jim Q8, Q19). Results: `docs/api-notes.md` "RT spike on SB2 (2026-11-27)"; plan: ZacAI `working/RT-workflow-plan-DRAFT.md` | S, spike | Seen on Prod 2026-11-06 (WO 369197573) | Claude |
| 5 | B-15 | Provider-side PM WOs: find PM WOs and move them through the process. Subscribers cannot create PMs through the API, so the agent only picks up existing ones | L, spike | PM is a large share of real volume | Zac |
| 6 | B-26 | PM compliance flows: pass and fail documentation, and the related follow-up | L, spike | Builds on B-15 | Zac |
| 7 | B-05 | Per-location behavior overrides | M | Locations should differ in volume and trade mix | Claude |
| 8 | B-07 | Seasonal and holiday weighting (HVAC in summer). Zac 2026-12-15: holidays are not simply quiet; they can be busier at locations with more shopping traffic, so volume needs a dated multiplier calendar plus a per-location traffic class (high-traffic retail up, office or closed down). Design together with B-05 | M | Flat weekday activity is an easy tell | Claude |
| 10 | B-80 | Asset condition after repair: when a WO with an attached asset closes, the provider updates the asset (condition up, last service date) on a share of WOs, and an old repeat-repair asset gets a replacement. Spiked 2026-12-15: `PUT /assets/{id}` is ambiguous (500) and guessed sub-paths are 404, so no write route is known; blocked until we get the Swagger path for `UpdateAssetRepairStatus` and `UpdateAsset` (`docs/api-notes.md`) | M, blocked | Asset history that never changes after a repair looks seeded; pairs with B-13 | Claude |
| 11 | B-04 | Deep link from the console to the WO in the ServiceChannel Subscriber view, in place of a WO detail page | S, spike | Finds the WO URL pattern. Keeps the console small | Zac |
| 12 | B-09 | Scenario presets (quiet week, busy week, storm surge) | S | One click to change load | Claude |
| 14 | B-16 | Clock speed-up mode for demos on SB2 | M | A full lifecycle in minutes | Claude |
| 15 | B-29 | Avoided WOs: Guided Troubleshooting resolves the issue, and duplicate WOs are detected and avoided | L, spike | Tests the "WO never gets created" paths. Must not flag a B-27 child as a duplicate of its parent | Zac |
| 16 | B-30 | Site audits that result in WOs created | L, spike | A second source of WOs besides the issue list | Zac |
| 17 | B-31 | Snow and landscaping WOs done by providers with CIWO | L, spike | CIWO has its own check-in model | Zac |
| 18 | B-68 | Warranty workflow for assets. Seeded assets carry no active warranty (B-67 sets none). This item covers warranty data on assets (priority, category, expiration, provider; the API shape is only partly known, see `docs/asset-seeding-research.md`), and WOs that route or behave differently while a warranty runs (warranty provider overrides trade dispatch) | L, spike | Out of scope of B-67 by decision (2026-11-02) | Zac |
| 19 | B-33 | FTM techs and FTM WOs through the process | L, spike | Needs the FTM product model first | Zac |
| 20 | B-32 | Quarterly RFP: a Subscriber runs an RFP with several bidding providers, then issues WOs to the winners | XL, spike | Needs several provider connections and contract changes | Zac |
| 21 | B-34 | RT workflows | XL, spike | Very hard. Last on purpose. Jim's RT doc (2026-11-20) names the API calls: check-in certificate gate, leak record/event, leak verification. Draft plan waits on Jim's answers (see B-94) | Zac |

## Ideas waiting for a spec
- **B-129 Role-to-action rules** (B-134 shipped in 0.29.0; the refusal log fills from now). Which of the ~29 profile role ids gates which action (status change on a COMPLETED WO, invoice pay) is unknown. Log each refusal with the user's role set, and when the data shows a role that every accepted user has and every refused user lacks, filter on it. Until then roles only expire refusals (B-126).
Zac's new ideas go here first, then get sized and ranked.

- Console filters in a side drawer (2026-11-12): the Dashboard, Audit and Locations filters take a lot of room. Three mockups (slide-over, docked panel, slide-over with quick views) were built in `ZacAI/working/filter-mockups/` but not reviewed, and Zac set the idea aside. Pick this up if the console gets crowded again.

## Done
| ID | Item | Version |
|----|------|---------|
| B-13 | Repeat issues and recalls (B-28 merged in): sliders `repeat_issue` 2% and `recall` 1%. A repeat reuses the issue (same location, trade, equipment, problem) of a finished WO 30 to 90 days old, a recall one 30 days old or less and sends `RecallWorkOrder`. Both reuse the earlier WO's asset when it had one, at most 3 per issue, no asset needed. SB2 spike: no repeat flag in the API. Recall link still unverified in the UI | 0.30.0 |
| B-131 | Tidy: every hour the agent closes unfinished plans with nothing pending or failed and no activity for a day, closes WOs ServiceChannel no longer has (not found, due over 3 days ago), and a finished incident no longer blocks the next one at its location | 0.29.0 |
| B-124 | Linked children use creation slots: an incident parent's children spend that location's later slots for the day, so `wo_per_month` counts them | 0.29.0 |
| B-132 | `scripts/live_sb2.py` takes the data-dir lock and refuses when an agent runs on that folder | 0.29.0 |
| B-134 | Permanent refusal log (`refusal_log`, migration 6): time, kind, user, roles, Account Payable Manager, HTTP status and detail per refused step | 0.29.0 |
| B-133 | `web/app.py` split: `page()` context in a `banners()` helper, Dashboard, Errors and Behavior routes in `routes_*.py`. Behavior unchanged | 0.29.0 |
| B-81 | Photo library re-saved at JPEG quality 60 (`scripts/shrink_photos.py`, dev tool, no new dependency): 24.3 MB to 16.8 MB | 0.29.0 |
| B-65 | Rework variety: sliders `rework_again` (a second rework round) and `rework_proposal` (return visit opens with a proposal the Subscriber approves). Both default 0. Verified on SB2 (2026-12-14, WO 372972099): Unsatisfactory, proposal created and approved, return check-in, check-out, review confirmed. The second round is covered by unit tests only | 0.29.0 |
| B-130 | Verified linked WOs on Production (read-only, 2026-12-14): the 3 follow-up children (372968794, 373384124, 373447885) each show the parent in `LinkedInWorkOrders`, the parent shows the child in `LinkedWorkOrders`, the child description starts "Found on WO {parent}", and the parent has a note naming the child. Not yet seen on Prod: an incident parent (none created so far; the slider is 1%). Closes B-121 | 0.27.0 |
| B-121 | Verified linked WOs live on SB2 (2026-12-14): incident parent 372972038 and its children carry `LinkedWorkOrders` / `LinkedInWorkOrders`, "Part n of N" descriptions and one listing note on the parent; a found/followup pair (372972053, child 372972055) links, with the finding named in the child and a note on the parent. Sliders were back at 2% and 1%. Prod: the first linked WO there is still to be read (read-only). Caveat: a test run beside the live SB2 agent ran the incident step in two processes and made 11 children for a 6-part incident; this is the known double-run risk, not an agent bug | 0.27.0 |
| B-122 | Record why the agent paused (`pause_why`: who and when) and show it in `status`, the doctor and a banner; an update pause that never finished is resumed after 15 minutes | 0.28.0 |
| B-128 | Permission snapshot per user on Connections (roles, Account Payable Manager, limits, last read, refused actions) | 0.28.0 |
| B-123 | Reload issue list button in Settings | 0.28.0 |
| B-125 | Parent and child links on the Dashboard week table, the stage lists and `agent plan` | 0.28.0 |
| B-126 | Permission snapshot per user (profile roles and Account Payable Manager flag, with the limits already cached) and a recheck on refusal: a refusal is saved with the user's permission fingerprint and holds only while it is unchanged; a failed profile read is fail-open (Prod `jhef123` vs `ProductTeam`, 2026-12-09). Display on Connections and role-to-action rules are B-128 and B-129. The Cancel status write shares the No Charge fix (`common.sub_status`): jhef123 was refused 12 of 20 Prod cancels with 921 | 0.27.2 |
| B-127 | No Charge close tries each Subscriber user: a user refused with 921 no longer fails the step (Prod 2026-12-09, WO 372953029; jhef123 refused, ProductTeam accepted). The pin on the step belongs to the Provider, so the old rotation blamed the wrong user | 0.27.1 |
| B-27 | Linked WOs. Scenario A: a provider finding after the final check-out leads to a follow-up child in a paired trade (`followup_found`, 2%). Scenario B: an incident parent (Disaster Recovery) whose assessment creates every child of a template at once, scheduled by phase (`followup_incident`, 1%; templates storefront, roof leak, burst pipe). Nine issue-list rows added and loaded on SB2 and Production 2026-12-03. Issue-list cache cut from 7 days to 1. Not yet watched live on SB2 | 0.27.0 |
| B-111 | Verified live: Close out WO on a real failed row (SB2 2026-12-02, 36 dead rows closed, failed 37 to 0, nothing written to ServiceChannel) and a second-tech step ending done (Prod: 11 second-tech check-ins and 11 check-outs done, latest 2026-11-23, 0 failed steps). Dropped: the refrigerant fail message (replaced in 0.22.5) and the network breaker live test (Zac: will not run it; a unit test covers it) | 0.26.1 |
| B-112 (rest) | Manual-action cases checked on SB2 2026-12-02. Reject from On Hold works on invoices, so the agent holds invoices it would reject. A checklist question a person answered first no longer stops the agent answering the rest (bug fixed). Dropped as not real: WO ON HOLD (not an API status) and proposal withdrawal (no such concept) | 0.26.1 |
| B-120 | Behavior sliders `proposal_hold` and `invoice_hold` (default 0): the Subscriber puts that share On Hold with a WO-specific comment and decides after the hold wait. Invoices the plan would reject were not held until the next release (reject from On Hold verified on SB2 2026-12-02) | 0.26.0 |
| B-112 (part 1) | A proposal or invoice a person put On Hold is decided after the hold wait (`proposal_hold_days`, `invoice_hold_days`, default 3, one deferral) instead of being overturned. Reject from On Hold verified on a Production proposal 2026-12-01 | 0.26.0 |
| B-83 | Issue lists with no CategoryId: the problem is kept and the create goes out with the category name; the server resolves the id (SB2). Not tried on Production | 0.26.0 |
| B-119 | Demo cleanup: one-time, Production-only job that clears old work orders, proposals and invoices at all of the Subscriber's locations, with preview and nightly runs | 0.25.0 |
| B-118 | Settings for the Subscriber's average time to approve or reject proposals and invoices (activity days from submission, default 3 each, 1 to 60) | 0.24.0 |
| B-95 | Confirmed on Prod: no 916 since 11-08, ZW123 create accepted 11-16 | 0.20.9 (confirmed 0.22.3) |
| B-116 | A declined WO shows as Scheduled again after its reassign and accept steps, not Declined until check-in | 0.22.4 |
| B-115 | Errors page shows only the last 3 days of creation errors and has a Clear button | 0.22.3 |
| B-114 | A user a step kind refused is tried last for 7 days (per-user refusal memory), cutting repeat 921 and 403 failures | 0.22.3 |
| B-113 | A WO a person reassigned to another provider (or deleted) parks its steps once with a Close out message instead of retrying (the first B-106 audit case after 0.22.0) | 0.22.2 |
| B-77 | Split `web/app.py` (848 lines) by page: Connections, Locations, Clean-up and Settings routes moved to `routes_*.py` modules with a `register(app, ...)` each; `app.py` is 421 lines. Behavior unchanged. The rest (Dashboard, Errors, Behavior) stays: it shares the page helpers | 0.22.1 |
| B-106 | Manual-action audit, first slice: an invoice set to NO CHARGE by a person, or a first submit refused 1105, ends the invoice steps instead of failing them; decide and pay steps do nothing when no invoice exists | 0.22.0 |
| B-110 | WO-specific wording: provider and subscriber proposal, invoice, invoice-fix and reject notes name the WO's equipment, area and location, with the generic lines kept as fallback | 0.22.0 |
| B-96 | Jitter in `Engine.snap` and `apply_gap`: a sleep gap or rework return lands 0 to 90 minutes after the window start, and equal times spread 1 to 10 minutes apart | 0.22.0 |
| B-108 | `scripts/release_prep.py X.Y.Z`: renames Unreleased in the CHANGELOG, bumps the version, runs the tests, prints the ARCHITECTURE hash and the doctor `doctor_stale` | 0.22.0 |
| B-88 | Database lock root cause: closed. Prod `agent.log` has no `database is locked` or open-transaction line since the v0.17.5 update (the last ones are from before 0.17.3) | 0.21.0 |
| B-101 | Network circuit breaker: network failures use no attempts, 3 in 2 minutes open a soft pause that probes with one step a minute and resumes by itself; Telegram alerts that could not be sent are queued and resent | 0.21.0 |
| B-109 | Blocked WOs visible: the Errors row shows how many later steps wait behind a failed step, and `doctor.py` reports `blocked_pending` | 0.21.0 |
| B-107 | CI macOS 3.11 flake: root cause was a test, not the runner. Adding a Subscriber user in the web tests made a real dashboard call to SB2 that stalled 60 s+ on slow networks (127 s on Python 3.11 locally, hung on the macOS runner). The test fixture now stubs the transport: 5 s | 0.20.16 |
| B-117 | Behavior slider (default 100) that attaches a seeded refrigerant asset to HVAC and Refrigeration WOs without one before the final check-out. No Refrigeration assets in the catalog yet | 0.23.0 |
| B-94 (part 3) | Prevention at the final check-out also covers HVAC and Refrigeration WOs with no asset | 0.23.0 |
| B-94 (part 2) | The agent attaches refrigerant assets to new work orders again (`assets._refrigerant_types` removed) | 0.22.6 |
| B-94 (part 1) | Answer the refrigerant prompt "no" as the Subscriber before check-out and again on a WO found in PENDING REFRIGERANT USE, so the review and invoice go through. Verified on SB2 2026-11-27 (live handlers, two WOs). Replaces the B-102 park | 0.22.5 |
| B-102 | Refrigerant stopgap: a WO at COMPLETED / PENDING REFRIGERANT USE now fails the step at once with one clear message (record usage or cancel in ServiceChannel, then Close out) instead of running later steps into 921/904. Spike: the six hold WOs carry no asset id in the agent (`equipment` is the generic label, `asset_tried` set), so the RTU did not come from an agent-attached asset; where it came from on the ServiceChannel side is still unknown | 0.20.16 |
| B-103 | Close out WO button on the Errors page: skips the WO's open steps and marks it cancelled in the agent, with a confirm dialog; writes nothing to ServiceChannel | 0.20.16 |
| B-104 | Engine error hygiene: `Skip` is handled once in `Engine.tick`; a step error is never blank (exception class shown); the alert uses the same text | 0.20.16 |
| B-100 | A second-tech check-in/out with no second tech available failed with a blank error: `guarded()` now treats the user pick's Skip as done, because the live-WO read raises it before `checkio` can catch it | 0.20.15 |
| B-99 | Star-rating and rework messages name the work order: low-rating comment, provider return note and second review use the WO's trade, equipment, store, area and last-visit day; generic issue labels are not quoted | 0.20.14 |
| B-98 | Seed assets from the console: a Seed button per location on the unseeded-assets banner approves the location and seeds in the background, with progress and Retry | 0.20.13 |
| B-97 | A person approves an invoice before the agent's reject: `invoice_decide` skips the planned resubmit steps, and a resubmit refused with 1105 ends as done, not failed | 0.20.12 |
| B-90 | Recorded-response tests: `scripts/record_fixtures.py` saves one real response per endpoint the agent reads (personal data removed) into `tests/fixtures/`; `tests/test_recorded.py` runs the parsers against them in CI | 0.20.5 |
| B-89 | Factory reset and restore wait for the step in progress (`reset.quiesced`); Restore button in Settings > Backups (`restore_live`); backups in the same second no longer overwrite each other | 0.20.0 |
| B-87 | Check setup button on Setup: live sign-in, dashboard and Rank 1 tests with a fix next to each problem | 0.19.0 |
| B-86 | Alert after 3 failed creates in a row (`create_failed` event) | 0.19.0 |
| B-85 | Setup audit: guided checklist with help per step (Provider ID, enabled location, Rank 1), actionable error hints, validated connection flows; Factory reset in Settings with backup, typed confirmation and warnings | 0.18.0 |
| B-82 | Open transactions outside the loop are committed: the Telegram poller after each pass, clean-up threads when they end, and web request threads by a middleware once no request is in flight. Each logs which one leaked | 0.17.5 |
| B-84 | Smoke run no longer stores a setting as null: a key that did not exist is deleted after the run (`Store.drop`) | 0.17.4 |
| B-62 | Split `handlers.py` into the `handlers/` package by area (runtime, common, guard, notes, field, checklists, review, invoices, proposals). Behavior unchanged | 0.17.4 |
| B-78 | Scheduled SB2 smoke run (`smoke.py`): an SB2 instance runs a full WO with photos, checklists and rework every 7 days and sends the result as an alert; Settings toggle and Run now. Needs Telegram set up on the SB2 instance to arrive | 0.17.0 |
| B-74 | Sleep-gap shifting (`Engine.snap`, `apply_gap`) and the rework return read activity hours in the location's time zone; plans, the Creator and clean-up already did | 0.16.0 |
| B-79 | Errors page groups failed steps by kind and error (digits blurred) with count, first and last time, WO list, hints for 1104 and 403/100, and Retry all / Skip all | 0.16.0 |
| B-76 | Dropped the unused `roles` table (migration 4, database version 4); migration 1 now creates it itself | 0.16.0 |
| B-71 | Daily limits on WOs created (40) and API calls (3000): reaching one pauses the agent and sends an alert; set on Behavior, 0 = off | 0.15.0 |
| B-72 | `agent get` shows `***` for tokens, secrets, passwords and encrypted values | 0.15.0 |
| B-73 | CI and release workflows use `actions/checkout@v6` and `actions/setup-python@v6` (Node 24) | 0.15.0 |
| B-75 | Photo rotation: a new pick avoids the sets of the last 10 WOs at the same location (usage counts on the console not built) | 0.15.0 |
| B-14 | Photos match the trade and issue (`BY_ISSUE`), 64 sets. Closed 2026-11-03 by Zac: the 40 older sets still show cables in the background; replace them only if someone complains | 0.14.3 |
| B-63 | Dropped the unused `contracts` table by migration (database version 3) and fixed stale lines in the docs | 0.14.3 |
| B-67 | Asset seeding finished: `audit` and `enrich` read the asset list once, and a Dashboard and Locations banner shows where a Rank 1 trade has no seeded assets, with Dismiss (earlier work in 0.13.0) | 0.14.3 |
| B-64 | Dashboard stage tiles open a list of the WOs in that stage | 0.14.2 |
| B-91 | Dashboard dropdown removed: the Subscriber user's own dashboard is read from the profile and shown on Connections; B-70 banner and sample check removed | 0.20.0 |
| B-93 | Per-user Check dashboard button on Connections; a Subscriber user is checked on add; no dashboard means no Create WOs | 0.20.2 |
| B-92 | A create uses one Subscriber user from pool to POST; Connections and Check setup show every Subscriber user's dashboard | 0.20.1 |
| B-70 | Dashboard mismatch warning (selected dashboard vs the Subscriber user's active one) and the setup note | 0.14.2 |
| B-23 | WOs can be created with a seeded asset attached (Behavior slider, default 0) | 0.14.0 |
| B-24 | Providers attach a seeded asset at first check-in (Behavior slider, default 0) | 0.14.0 |
| B-54 | Cleanup sweep follows Activity days (it skipped weekends whatever days were picked) | 0.11.3 |
| B-55 | `scripts/bump_version.py` sets all version files together; the sync test now also checks `Cargo.lock` and `package-lock.json` | 0.11.3 |
| B-56 | `scripts/live_sb2.py`: one full work order run on SB2 as a release check (refuses Production) | 0.11.3 |
| B-59 | Dashboard remembers Hide done and Hide skipped (`dashboard_hide`) | 0.11.3 |
| B-66 | Blocked steps no longer starve the tick: `Engine.due` leaves out steps behind a failed or not-yet-due earlier step of the same WO, so stuck plans cannot fill the per-tick window. Steps that are all due still run in order in one tick, so catch-up after sleep is unchanged | 0.12.2 |
| B-60 | A rated review reads the live WO first: already CONFIRMED = done, any status other than COMPLETED parks the step on the Errors page (feedback is refused outside COMPLETED / PENDING CONFIRMATION). Also fixed: the engine now re-reads a step's row before running it, so steps a handler inserts mid-tick (rework, invoice resubmit) run before the steps that followed | 0.12.2 |
| B-61 | `scripts/live_sb2.py --rework`: rates every review and makes the first one unsatisfactory, through the return visit to a second rated review and on to payment. PASS on SB2 | 0.12.2 |
| B-25 | Star ratings and rework: Behavior sliders `star_rating` and `rework` (default 0). A rated review posts feedback; 1 or 2 stars sets the WO to Unsatisfactory, the provider returns onsite, and the Subscriber reviews again (one round at most). Verified on SB2 | 0.12.0 |
| B-58 | Retired the desktop app (Tauri shell, packaging, installers, welcome page, desktop CI and the Python code only it used). The source install is the supported path; rebuild later if there is a reason to pivot (git history keeps it, last shipped in 0.11.3) | 0.12.0 |
| B-52 | Before photos attached when a WO is created, picked by trade from the photo library, as the Behavior slider `photo_before` (default 0). Verified on SB2. Prod check is in B-57 | 0.11.0, slider in 0.11.1 |
| B-53 | After photos on the provider's closing note, from the same set as the before photo, as the Behavior slider `photo_after` (default 0). Verified on SB2. Prod check is in B-57 | 0.11.0, slider in 0.11.1 |
| B-51 | Pick up WOs people create by hand at our locations and give them a plan (hourly, Settings toggle, on by default). Guards: held by our provider, trade where Rank 1 is ours, created in the last 7 days, no protect label; foreign-provider WOs ignored. Ran on SB2 (planned 10 WOs, accept for OPEN ones). Not run on Prod; the IN PROGRESS path was only unit-tested | 0.9.0 |
| B-12 | Invoice variety and validation: line-item invoices (labor at time on site and agreed rate, materials), rate-mismatch and extra-hours flaws, Subscriber rejects on API flags or hours, Provider resubmits. Over-NTE (error 1104), partial and credit memo on one WO (error 1105) dropped: the API refuses them. Not tried: negative lines in one invoice, a separate spike if wanted | 0.8.0 |
| B-39 | Pick up manual changes: proposal and invoice decisions, user-cancelled or completed WO, user check-in, a live-WO read before every write, a rescheduled WO (visit and later steps shift), NTE and priority edits read into the plan, and an unrecognized status or provider parks the plan on the Errors page. Not tried live: changing NTE or priority in ServiceChannel (only the read is confirmed) | 0.7.0, 0.7.1 |
| B-08 | Emergency timing: read WO priority and ETA. Any WO with an ETA under 8 hours gets more activity, including back-and-forth notes that confirm provider availability before the visit (Done on branch v0.7: ETA-driven emergency plans for created and finishing-cleanup WOs) | 0.7.0 |
| B-11 | Provider declines (low rate) and reschedules (higher rate). A reschedule is the Provider moving the scheduled date later than the original date set by the issue list (Done on branch v0.7: sliders default 0; spike in api-notes) | 0.7.0 |
| B-20 | Reassign WOs between providers, for example after a decline or a no-show (Built on branch v0.7 for the decline path: slider default 0; spike in api-notes. Live-tested on SB2: decline path, no-show path (setting Provider no-shows %), and the API accepts a reassign after check-in. Not built: a plan setting that reassigns mid-job on purpose) | 0.7.0 |
| B-48 | Spike: two-tech visits on Prod. A second check-in on an occupied WO works; the first tech out must use PartsOnOrder so the WO stays open for the second (fixed in 0.6.1) | 0.6.1 |
| B-47 | Capabilities on users replace the Roles page: Can do checkboxes on Connections, random pick among users of the WO's provider, same tech checks in and out of a visit, optional two-tech visits (Behavior slider, default 5%). Second-tech check-in on an occupied WO is not yet verified on SB2 (see B-48) | 0.6.0 |
| B-03 | Database backups: Back up now, last 10 kept, backup before each clean-up run, CLI restore. Machine move = copy the data folder (no separate settings export) | 0.6.0 |
| B-21 | Mark approved invoices as PAID (`POST /invoices/{id}/Payment`, verified on SB2) | 0.6.0 |
| B-40, B-41 | Idle-WO clean-up: preview and cancel, Clean up now, daily sweep (cancel or finish), protect label | 0.5.0 |
| B-46 | Add several locations at once (checkboxes plus pasted store IDs or CSV) | unreleased (0.4.2) |
| B-02 | Contract resync and skipped-trades report (daily refresh already existed; added Refresh now and the Skipped trades table) | unreleased (0.4.2) |
| B-42a, B-42b | Telegram alerts and action buttons (in-app setup guide, one bot per instance) | unreleased (0.4.0) |
| B-45 | One app for Production and SB2 (SB2 copy on demand inside the app's data folder, tray switch, update and quit cover both) | unreleased (0.4.0) |
| B-44 | Desktop app (Tauri shell + frozen Python agent, welcome page, tray, in-app updates) | 0.3.0, updated through 0.3.5 |
| B-35 | Fix failing creates: pre-check the location dashboard lookup | unreleased (0.1.0) |
| B-38 | Proposal create, link and approve; invoice reject | unreleased (0.1.0) |
| B-43 | Location picker from the Subscriber's locations | 0.2.0 |
| B-36 | Setup page card for the Subscriber/Provider check-in permission: per-Provider status and a ready-to-send support request | 0.3.4 |
| B-37 | Provider resubmits a corrected invoice after a reject, with its own invoice number (the reject and resubmit path has not run live on SB2 yet: no WO has rolled it) | 0.3.4 |

## Dropped
| ID | Item | Reason |
|----|------|--------|
| B-49, B-50 | Mac killing the ad-hoc signed desktop app, and Developer ID signing and notarization | Desktop app retired (B-58); the source install is not affected |
| B-06 | Realism report | Zac: not wanted |
| B-69 | Create WOs without the issue fields when the user's dashboard does not serve the item | Zac 2026-11-05: an empty ProblemCode is not acceptable on Production WOs. The mismatch is already handled without it: `Creator._resolves` asks issuechoice (which follows the user's active dashboard) before each create and redraws, and the B-70 banner shows when the selected and active dashboards differ. The remaining gap is B-91 |
| B-01 | Locations lookup by store ID, plus CSV bulk add | Lookup is covered by the loaded locations list with search (v0.2.x); the bulk part became B-46 |
| B-10 | Daily digest to Slack or email | Zac: not wanted |
| B-17 | Schedule heatmap on Day plan | Zac: not wanted |
| B-18 | Native app wrapper | Zac: not wanted. Reversed 2026-10-26, now B-44 |
| B-19 | Bulk auto-cleanup of leftover WOs | Replaced by B-41 (one-time clean-up) and B-40 (abandoned sweep) |
