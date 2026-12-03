# Linked work orders (B-27): why a parent gets a child

Decided with Zac 2026-12-02. Built in 0.27.0 (code: `handlers/linked.py`, `generator.INCIDENTS`, `Creator._incident_parent`). The point of this file is that anyone who opens a parent WO and its child in ServiceChannel can read one coherent story. A child with no reason would look like noise, so the agent creates one only for a reason listed here, and writes that reason into both records.

## What the API gives us (SB2 spike, 2026-11-29)
- `FollowupWorkOrder: {parent id}` on create links the new WO as a child. `PUT /workorders/{parent}/link?workorderIdToLink={child}` links two existing WOs, and `unlink` removes the links. The parent reads `LinkedWorkOrders`, the child `LinkedInWorkOrders`.
- The Subscriber makes the link. Provider use was not tried, so both scenarios are Subscriber actions.

## Decisions
- **Approved proposals stay on the same WO.** The work happens in the WO that carries the proposal (ServiceChannel has the `PROPOSAL APPROVED` sub-status for it). No child is made for an approved proposal.
- **Recall, rework, repeat issues and parts on order are not children.** They are B-28, B-25, B-13 and the PARTS ON ORDER sub-status.
- **"Temporary fix, permanent fix later" is not a scenario** (Zac).

## Rules that apply to both scenarios
1. **A child answers a finding in the parent.** The parent's provider note states what was found. The child is created after that note exists, never before.
2. **Same location. Same asset when the parent has one.**
3. **The Subscriber explains it twice.** A note on the parent ("Follow-up WO {child} created for {reason}") and a child problem description that names the parent WO and the finding. Wording follows the WO-specific style of B-110.
4. **The child runs a normal plan** (accept, check-in, check-out, review, invoice). It never reopens or changes the parent.
5. **Every child comes from a real issue in the issue list**, in a trade where one of our providers is Rank 1 at that location. If no issue matches, that child is skipped and the rest still go ahead. The agent never invents an issue.
6. **A child never gets a child of its own** (one level only).
7. **Duplicate detection (B-29) must not treat a child as a duplicate** of its parent.

## Scenario A: found on the visit, a different trade is needed
- **Story.** A tech finds a fault outside their trade, for example HVAC finds a failed electrical disconnect. The parent finishes the HVAC work. The Subscriber raises an electrical child.
- **Trigger.** The parent's final provider note names a second trade.
- **Timing.** The same day or the next activity day after check-out.
- **Parent shows.** Provider closing note: "Unit will not start: disconnect failed, needs an electrician."
- **Child shows.** A different trade from a fixed pairing (HVAC to ELECTRICAL, PLUMBING to GENERAL MAINTENANCE, and so on), description "Found on WO {parent}: {finding}", same asset.
- **Slider.** `followup_found`, share of eligible WOs that get one child. Zac's value: **2%**.

## Scenario B: an incident known from the start, several trades
- **Story.** An event damages the store and everyone knows several trades are needed. The first provider assesses the damage, and the Subscriber then raises all the other work orders at once, each tied back to the first.
- **Parent.** GENERAL MAINTENANCE / General Repairs / **Disaster Recovery** (already in the issue list, NTE $2,500). Its visit is the assessment, and its closing note lists the damage and the trades needed. The parent is the coordination record, not a repair.
- **Children.** Created in one burst right after the assessment note, so the set reads as planned. Each is scheduled by phase: **make safe** the same day, **repair** one to three days later, **finish** about a week later.
- **Parent shows.** Provider assessment note listing the damage, and one Subscriber note listing every child WO and its trade.
- **Each child shows.** "Part {n} of {total} of the incident on WO {parent}: {damage}", so a reviewer can see the whole set from any one record.
- **Several children share a trade.** GENERAL MAINTENANCE covers board-up, painting and sheetrock, so this is normal.
- **Slider.** `followup_incident`, share of newly created WOs that are an incident parent. Zac's value: **1%**. An incident adds 6 to 7 WOs, so this slider adds more load than its number suggests. Cap: one open incident per location at a time.

### Three templates (as built; every row is an issue in the shared issue list)
Priority, trade and NTE come from the issue list at run time; the tables show the values in the shipped file. A test checks that every template row exists in that file.

**Vehicle hits the storefront** (7 children)

| Phase | Item | Problem |
|---|---|---|
| Make safe | Windows/Glass Repairs | Board-up needed |
| Make safe | Windows/Glass Repairs | Shattered glass |
| Make safe | Trash and Debris | Trash removal |
| Repair | Windows/Glass Repairs | Storefront glass replacement (incident-only, $5,000) |
| Repair | Exterior Door | Door and frame replacement (incident-only, $4,000) |
| Repair | Lighting | All lights out |
| Finish | General Repairs | Exterior Painting Bid |

**Roof leak floods the sales floor** (6 children)

| Phase | Item | Problem |
|---|---|---|
| Make safe | Floors | Spill cleanup |
| Make safe | Lighting | All lights out |
| Repair | General Repairs | Ceiling Tile Repair and Replacement |
| Repair | General Repairs | Water damage restoration (incident-only, $5,000) |
| Finish | General Repairs | Interior Painting Bid |
| Finish | Carpet | Carpet cleaning |

**Burst pipe floods the back of the store** (6 children)

| Phase | Item | Problem |
|---|---|---|
| Make safe | Pipes | Burst pipe |
| Make safe | Floors | Spill cleanup |
| Repair | Drains | Floor drain backing up |
| Repair | General Repairs | Water damage restoration (incident-only, $5,000) |
| Finish | General Repairs | Sheetrock |
| Finish | Carpet | Carpet cleaning |

Left out on purpose: break-in (only 4 children, the weakest story), sheetrock and broken tile (extra rows that add volume, not a new trade).

### Limits to know about
- **Trades.** Our trades at HQ-NYC are DOORS, ELECTRICAL, FREIGHT EQUIPMENT, GENERAL MAINTENANCE, HVAC, JANITORIAL, KITCHEN EQUIPMENT and PLUMBING. REFRIGERATION is in the issue list but not ours there. There is no glazing, painting or flooring trade: glass sits under DOORS and GENERAL MAINTENANCE, painting and flooring under GENERAL MAINTENANCE. PLUMBING gained pipe and drain items on 2026-12-03 (Pipes: Burst pipe, Leaking; Drains: Clogged, Floor drain backing up; Toilet: Clogged; Sink: Leaking), so a burst-pipe incident can now be offered. Three incident-only repair rows were added at the same time: Windows/Glass Repairs "Storefront glass replacement" (General Maintenance, $5,000), Exterior Door "Door and frame replacement" (DOORS, $4,000) and General Repairs "Water damage restoration" (General Maintenance, $5,000). Ordinary WO creation leaves these three out (`generator.INCIDENT_ONLY`).
- **Cost realism.** The issue list's NTEs ($250 to $2,500) are far below a real storefront repair. The existing proposal mechanism can cover that, but it is not part of this item.
- **Rank 1.** A template row is skipped when none of our providers is Rank 1 for that trade at that location.

## Defaults and where the sliders sit
The sliders ship at Zac's values: `followup_found` 2% and `followup_incident` 1% (Zac 2026-12-02). This breaks the usual ship-at-0 pattern on purpose, so the CHANGELOG entry must say that existing instances start creating linked WOs after the update. Each slider goes at its place in the WO flow in `SLIDERS`, not at the end (ARCHITECTURE "Behavior slider order"): `followup_found` after the final check-out, `followup_incident` with the creation sliders.
