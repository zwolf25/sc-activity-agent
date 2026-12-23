# ServiceChannel API notes (from the spike)

Swagger JSON: `https://developer.servicechannel.com/api/docs?name=ServiceAutomation` (663 paths, v3). Base: SB2 `https://sb2api.servicechannel.com/v3`, token `https://sb2login.servicechannel.com/oauth/token` (password grant, Basic client auth).
Rate limit ~20 calls/min per integration app (429 + Retry-After).

## Verified live on SB2 (Subscriber app, read-only)
- Auth works with the sc-workorders MCP Subscriber app.
- HQ-NYC: `GET /odata/locations?$filter=contains(StoreId,'HQ')` -> Id 2006964438, SubscriberId 2014917582, StoreId HQ-NYC, name Union Square, tz America/New_York.
- Location trades: `GET /odata/locations(2006964438)/trades` -> GENERAL MAINTENANCE 112193, ELECTRICAL 112195, DOORS 112196, HVAC 120881.
- `GET /contracts?locationDbId=&providerId=` returns only `{Contracts:[{Id}]}`. Provider 2000078685 (SydeTech) has 3 contracts at HQ-NYC (matches DOORS, GENERAL MAINTENANCE, HVAC). Ids only, so rank detail needs another call (open).
- `GET /GetPrimaryRankedProviders/{subscriberId}`, `/GetPrimaryRankedProviderTrades/{subscriberId}/{providerId}`, `/GetPrimaryRankedProviderLocations/{subscriberId}/{providerId}/{tradeId}` work and return Rank 1 data (Locations one not yet called).
- `GET /odata/locations(id)/providers` is broken (500, ambiguous route).

## Write endpoints (from Swagger, not yet exercised)
| Step | Role | Call | Key fields |
|---|---|---|---|
| Create WO | Subscriber | `POST /workorders` | ContractInfo{SubscriberId,LocationId,TradeName,[TradeId],[ProviderId]}, Category, CallDate, Description, ProblemCode, Nte, ScheduledDate, Priority, IssueRequestInfo{AreaId}, Status{Primary,Extended}, DispatchSettingsInfo.IsTest |
| Accept WO | Provider | `PUT /workorders/{id}/accept` | Note |
| Note | both | `POST /workorders/{id}/notes` | Note, Visibility, Actor, ActionRequired |
| Check-in | Provider | `POST /workorders/{id}/universalCheckIn` | Latitude*, Longitude*, UserId, TechsCount, CheckInTime, WorkTypeId |
| Check-out | Provider | `POST /workorders/{id}/universalCheckOut` | Latitude*, Longitude*, PrimaryStatus, Resolution, CheckOutTime, UserId |
| Validate | Provider | `GET /workorders/{id}/validateCheckIn`, `validateCheckOut` | pre-check |
| Status | either | `PUT /workorders/{id}/status` | Status{Primary,Extended}, Note |
| Proposal create | Provider | `POST /proposals/CreateProposal` | body schema not in Swagger (open) |
| Proposal decide | Subscriber | `PUT /proposals/{id}/approve` / `reject` | Comment, RejectReasonCodeId; `GET /proposals/RejectionReasons`, `ApprovalReasons` |
| Invoice create | Provider | `POST /invoices` | InvoiceNumber*, WoIdentifier*, InvoiceTotal, InvoiceAmountsDetails, Labors[], Materials[] |
| Invoice decide | Subscriber | `PUT /invoices/{id}/approve?approvalCode&comments&category` / `reject?comments` | `GET /invoices/{subscriberId}/InvoiceRejectionReasons` |
| Issue list | Subscriber | `GET /subscribers/current/storedashboards/current/issuelist/areas`, `.../areas/{areaId}/problemcodes`, `/issuelist/issuechoice` | to find ProblemCode, AreaId, NTE per issue |
| Contracts | either | `GET /contracts` | locationId, locationDbId, providerId, trade, tradeId |

## Open questions for next spike steps
1. How the issue list yields NTE and ProblemCode for a trade (issuechoice).
2. Whether Provider actions need technician (UserId) objects, and lat/long (use the location's coordinates).
3. Proposal create body (Swagger shows `{}`), and the rule that check-in is blocked until a proposal is approved.
4. Does creating a WO without ProviderId auto-assign Rank 1 (expected).
5. Invoice requirements (`/invoices/{subscriberId}/InvoiceRequirements`) and approvalCode/category values.

## Issue list at HQ-NYC on SB2 (probed 2026-10-23)
- Areas: 13. Only BATHROOM and MECHANICAL return problem types, and only `Electrical` / `Lighting`. All other areas are empty.
- 12 issuechoice entries found, all Trade ELECTRICAL. Provider is ranked for DOORS, GENERAL MAINTENANCE, HVAC on SB2, so issue-list WOs would have no contract.
- Open: create a WO without an issue-list choice (free-form Trade/Category/Priority/NTE), or add HVAC/DOORS/GM issues to the SB2 issue list. Needs user decision after SB2 refresh.
- Full-tree crawl is too slow at 15 calls/min. Probe per area instead (`problemtypes` first, skip empty).

## Issue list dashboards (SB2 subscriber 2014917582)
- `GET /v3/api/subscribers/{sub}/issuelist/headers` lists dashboards: 2751, 2752, 3151, 3498, 4448, 5216 (each has `DashboardId`, xlsx `IssueListUrl`).
- Chosen for testing: 3151 "Asset Dashboard 61526.xlsx". Its xlsx has Doors, HVAC, General Maintenance and Electrical.
- `storedashboards/current` for HQ-NYC returns only Electrical/Lighting, so HQ-NYC is probably not assigned to 3151. Unconfirmed.
- Explicit `.../storedashboards/3151/issuelist/fields` works; `areas/{id}/items` returns 500 (ambiguous route).
- Setting planned: per-location "Issue list dashboard" (default `current`).
- **Issue list load, 2026-12-03 (SB2, dashboard 2752).** Zac loaded the 196-row file with 9 new rows (6 plumbing, 3 incident-only repairs). SC accepted it as is: `storedashboards/2752/issuelist` returns all 196, with NTEs of $4,000 and $5,000 kept (no cap on load). The agent caches that list (`issuelist-{dashboard}.json`, `Creator._issues`), so a running instance does not see a newly loaded list until the cache file expires or is deleted. The cache was 7 days; from 0.27.0 it is 1 day.

## Choosing the dashboard explicitly (resolved)
- `storedashboards/current` follows the token user's active dashboard (ProductTeam's is a hotel demo list). Do not use it.
- `GET /v3/api/subscribers/{sub}/storedashboards/{dashboardId}/issuelist` returns the whole issue list in one call. No crawl needed.
- Shape: `ProblemTypes[].Items[].Problems[]` with `Name, Trade, TradeId, Priority, Category.Default, CategoryId, Nte, ApprovalCode`.
- Dashboard 3151 on SB2: HVAC 18, DOORS 21, GENERAL MAINTENANCE 39 problems (also ELECTRICAL 35, REFRIGERATION 52, KITCHEN EQUIPMENT 12). Example HVAC: Heating/Air Conditioning > HVAC RTU > Coil Cleaning, NORMAL, NTE 50, TradeId 120881.
- Setting: dashboard ID per Subscriber connection (dropdown from `/api/subscribers/{sub}/issuelist/headers`), replaces the per-user idea.
- Open: this response has no area. Check what WO create needs for area/location fields.

## First SB2 WO create (2026-10-23, WO 367411660, HQ-NYC, HVAC)
Working `POST /v3/workorders` body (Subscriber token):
`ContractInfo{SubscriberId, LocationId, StoreId, TradeName, TradeId}`, `Category`, `CategoryId`, `Priority`, `Nte`, `CallDate`, `ScheduledDate`, `Description`, `ProblemCode`, `IssueRequestInfo{AreaId, ProblemType, AssetType=item name}`, `IssueListHeaderId` (110058 for dashboard 3151), `DispatchSettingsInfo{IsTest, NotificationDisabled}`, `ApiRequest: true`.
- `IssueListHeaderId` is what selects the issue list; without it error 502 "Cannot find issue choice" (it uses the user's active dashboard).
- Do NOT send `Status`: every value gave 503 "Invalid work order status". Omitted: created 201, status OPEN.
- Response `{"id": ..., "Warning": "Failed to verify NTE"}`. WO NTE = 50 as sent.
- Each failed attempt (400) still leaves a VOID/CREATING shell WO (367411653..659 here). Validate before posting; the agent must not retry blindly.
- AreaId taken from `current` area list (18806 MECHANICAL). Not validated against dashboard 3151.

## Area, no-contract and validation tests (SB2, 2026-10-23)
- DOORS (Doors > Automatic Door > Making loud noise, area 3 SALES FLOOR): 201, WO 367411673.
- Bad AreaId 999999: 502 "Cannot find issue choice" (same text as a bad issue; area is part of the lookup). Leaves a VOID shell.
- ELECTRICAL (Appliance > Refrigerator, area 18806): 502 same text, so the no-contract error was NOT reached; the issue-choice lookup fails first. No-contract error still unobserved.
- Valid items per area: `GET /v3/api/subscribers/{sub}/storedashboards/{id}/issuelist/areas/{areaId}/items?problemType=&locationId=`. Areas 3 and 18806 both return every problem type/item of our 3 trades, so either works for HVAC, DOORS, GENERAL MAINTENANCE.
- Area IDs are global per name (SALES FLOOR=3). The 3151 area names (SALES FLOOR, MACHINE ROOM, FRONT END, ROOFTOP, ...) have no ID lookup from the API; only IDs from the user's `current` list are known. Agent plan: validate (area, problemType, item) via the `items` route, cache, and pick only validated combos.
- Notes endpoint: `/workorders/{workorderId}/notes` (schema not read yet).

## No-contract / foreign-provider test and subscriber notes (SB2)
- ELECTRICAL at HQ-NYC (Electrical > Electrical Panel > Breaker Issues, area 3): 201, WO 367411678, auto-assigned to **Brad's Demo Co (2000056978)**, not our provider. So a trade with no contract for us is not an error when another provider holds Rank 1. The agent MUST filter by Rank 1 = ours before creating, or it leaves WOs it cannot progress.
- True "no valid contract at all" error still unobserved (needs a trade nobody is ranked for).
- Subscriber note: `POST /v3/workorders/{id}/notes` body `{"Note", "NotifyFollowers": false, "DoNotSendEmail": true}` -> 201 `{id, documentId}`. `GET .../notes` returns `Notes[]` with `CreatedBy`, `NoteData`.
- SC adds a system note on dispatch: "Service Request has been dispatched to <provider> ... with USD <nte> NTE."
- `GET /v3/contracts?locationId=...&trade=...` returned 503 "Location is not found"; use the params that worked in the earlier contracts spike (`locationDbId`).

## Rank 1 eligibility (verified)
`GET /GetPrimaryRankedProviderTrades/{sub}/{provider}` then `GET /GetPrimaryRankedProviderLocations/{sub}/{provider}/{tradeId}` (list of location ids). HQ-NYC (2006964438) is in DOORS, GENERAL MAINTENANCE and HVAC and not in ELECTRICAL or PLUMBING, matching why the Electrical test WO went to Brad's Demo Co. Implemented as `generator.rank_one_trades`.

## Write endpoint schemas read from Swagger (2026-10-23)
- Proposal approve/reject: `PUT /proposals/{id}/approve|reject` body `{Comment, RejectReasonCodeId, ReasonString, Actor, PinNote}`. Reject reasons: `GET /proposals/RejectionReasons` -> {1 More information required, 2 Change in scope of work, 3 Total Amount (Higher than expected), 4 Materials, 5 Labor, 6 Other, 7 Work no longer needed}.
- Proposal create: `POST /proposals/CreateProposal` body schema is untyped in Swagger. Needs a Provider-side spike. `GET /proposals/ApprovalReasons` needs Trade/TradeId.
- Invoice create: `POST /invoices` body `{InvoiceNumber*, WoIdentifier*, InvoiceDate, InvoiceTotal, InvoiceAmountsDetails{Labor,Material,Travel,Freight,Other}, Labors[], Materials[], ...}`. Requirements: `GET /invoices/{sub}/InvoiceRequirements`.
- Invoice approve: `PUT /invoices/{id}/approve?approvalCode=&comments=&category=` (query params, all required). Reject: `PUT /invoices/{id}/reject?comments=&isNotifyProvider=`. Rejection reasons: `GET /invoices/{sub}/InvoiceRejectionReasons`.
- Provider: `PUT /workorders/{id}/accept {Note}`, `POST .../universalCheckIn {Latitude*, Longitude*, WorkTypeId, UserId, TechsCount, CheckInTime}`, `POST .../universalCheckOut {Latitude*, Longitude*, PrimaryStatus(Completed|WaitingForQuote|PartsOnOrder|Incomplete|InProgress|NoStatusChange), ActionStatus(Complete|Cancel), Resolution, CheckOutTime}`, `POST .../resolution {Resolution}`.
- Subscriber review/complete: no dedicated endpoint; `PUT /workorders/{id}/status {Status{Primary,Extended}, Note}` (valid values unknown; Completed is reached via provider check-out `PrimaryStatus: Completed`).
- Cancel: `PUT /workorders/{id}/status {"Status":{"Primary":"COMPLETED","Extended":"CANCELED"},"Note":...}` returns 200 (verified on SB2, WO 367411678, Subscriber token). VOID is NOT settable through the API: `{Primary:"VOID"}` gives 904 "Invalid WorkOrder status" with any Extended value. `GET /workorders/statuses` lists only OPEN, IN PROGRESS (7 extended), COMPLETED (CANCELED, CONFIRMED, NO CHARGE, ...). VOID appears only on failed-create shells (Primary VOID, Extended CREATING). Zac asked for VOID: needs UI or a different permission, so the agent uses COMPLETED/CANCELED.

## Create fails for many issues: cause found (2026-10-23)
`POST /v3/workorders` returns 502 `Cannot find issue choice for AreaName = ''` for issues that exist on dashboard 3151 but not on the
location's own dashboard (Windows/Glass Repairs > Tinting, Doors > Exterior Door, Baler), and leaves an unremovable VOID shell.
The POST resolves the issue on the location's dashboard and ignores `IssueListHeaderId`/`AreaId`/`ExtendedAreaName`.
`GET /issuelist/issuechoice?problemType=&equipmentType=&problemCode=&locationId=` WITHOUT `setupId` runs the same lookup read-only and
returns 400 for exactly the failing issues. With `setupId=3151` it returns 200 for them, so it is not a valid pre-check. The creator
calls the no-`setupId` form before each create. Verified live: HVAC RTU, Doors > Automatic Door and General Repairs > Sheetrock all
created; WOs 367411794, 799-801 assigned to SydeTech where checked and cancelled via the cleanup path.

## Provider spikes on SB2 (2026-10-26)
Provider app and user (SydeTech, Production app does not exist on SB2; a separate SB2 app was registered) work.
- `PUT /workorders/{id}/accept {Note}` verified: 200, WO becomes IN PROGRESS / DISPATCH CONFIRMED.
- `POST /workorders/{id}/notes` as Provider verified: 201.
- `GET /workorders/{id}/validateCheckIn` needs `latitude`/`longitude` query params, else `IsOutsideGeolocation` is true. A WO scheduled 2 days out reports `IsOutsideAcceptableTimeframe` true.
- `POST .../universalCheckIn` returns 403 error 804 "User has no permissions" for WorkTypeId 1 and 2 even with a valid timeframe and geolocation. Swagger says Repair and Travel work types need a special check-in/out permission on the user. Blocked until the provider user is granted it.
- Check-in permissions are subscriber/provider relationships, not user rights (guide /guides/checkin/before-you-start/): XML check-in/out (enabled between a subscriber and one provider by ServiceChannel after the contractor request form; also allows passing check-in/out dates) and GPS check-in/out (enabled for the whole subscriber by ServiceChannel, sets the GPS radius). A user permission change did not clear the 804 (retested with a fresh token, 2026-10-26).

## Provider lifecycle on SB2 after check-in permission (2026-10-26, WO 367500971)
- `universalCheckIn` {Latitude, Longitude, TechsCount, CheckInTime}: 200 `{MechanicId}`, WO becomes IN PROGRESS / ON SITE. Works once ServiceChannel support enables check-in/out for the Subscriber/Provider pair.
- `universalCheckOut` {Latitude, Longitude, CheckOutTime, PrimaryStatus: Completed, ActionStatus: Complete, Resolution, TechsCount}: 200, WO becomes COMPLETED / PENDING CONFIRMATION. Same MechanicId as the check-in.
- Subscriber review: `PUT /workorders/{id}/status {Status:{Primary:COMPLETED, Extended:CONFIRMED}, Note}` returns 200 (COMPLETED/PENDING CONFIRMATION to COMPLETED/CONFIRMED). The handler's review step must use this, not only a note.
- `POST /invoices` (handler body) returns 400 error 1145: the provider "has an outstanding balance with ServiceChannel... update your Payment Method in Fixxbook". Provider account setup issue, not a body error. Blocks invoice, approve and reject spikes. `CanCreateInvoice` stayed false after CONFIRMED.
- Fixxbook block cleared (2026-10-26): a Super Admin opened Fixxbook CSA Billing, marked the provider "paid by check" and extended the grace period. Needed for every demo provider that hits error 1145. Added to README Prerequisites.
- `POST /invoices` (WoIdentifier, InvoiceNumber, InvoiceDate, InvoiceTotal, InvoiceAmountsDetails{LaborAmount, MaterialAmount}) returns 201 `{"Id": 180704845}`. Key is `Id`, capital I. WO stayed COMPLETED/CONFIRMED with CanCreateInvoice false, but the create still worked.
- `PUT /invoices/{id}/approve?approvalCode=&comments=&category=REPAIR` as Subscriber returns 204; `GET /invoices/{id}` Status APPROVED. Empty approvalCode accepted.
- Full SB2 lifecycle verified end to end on WO 367500998: create, accept, check-in, check-out, review, invoice, approve. Reject and proposals still unexercised.

## Invoice reject (verified on SB2, 2026-10-26)
`PUT /invoices/{id}/reject?comments=&isNotifyProvider=true` returns 204 and the invoice Status becomes `REJECTED`. The WO stays COMPLETED/CONFIRMED.

## Proposals (verified on SB2, 2026-10-26)
- `GET /proposals/CheckProposalCreation?subscriberId&providerId&locationId&tradeId&currency` returns the request model as a pseudo-JSON string. `POST /proposals/CreateProposal` (Provider) needs `version, subscriberId, providerId, locationId, tradeId, currency, proposalNumber, description, notificationEmails, costsIncurredToDate, materials[], materialsAnswer, installationLabor[], installationLaborFlatFeeLabor, nonInstallationExpenses{travel{ofTrips,charge},fees,nonInstallationLabor}, nonInstallationExpensesOther, freight, freightOther, tax{...}`. Returns the bare proposal id (200). All seven installationLabor lines are required (error 503 names the missing ones): Regular Hours, Overtime Hours, Double Time / Holiday Hours, Helper Regular Hours, Helper Overtime Hours, Helper Double Time / Holiday Hours, Subcontractor Labor.
- The create call has no WO field. The Subscriber links it with `PUT /proposals/{id}/assignWO` (body is the bare WO id, 204, Subscriber only), then `PUT /proposals/{id}/approve` (204). Proposal Status becomes Approved.
- Check-in after the approved proposal succeeded in the engine run (WO 367501276).
- A WO payload nests the provider as `Provider.Id` (no `ProviderId` key).
- Reject verified (WO 367501315): `PUT /proposals/{id}/reject {Comment, ActionSource, RejectReasonCodeId}` returns 204. A second CreateProposal for the same WO then worked, was linked and approved, and the plan continued to check-in, invoice and approval.

## B-39 spike: user acts before the automation (SB2, 2026-10-26)
- User approved a proposal first: the planned `assignWO` returns 400 error 503 `Proposal already approved`. The step retried, so a plan stalls on its own proposal step. The agent must read the proposal status before acting.
- User rejected a proposal and the plan still said approve: `assignWO` returned 204 and `approve` returned 204, so the agent silently approved a proposal the user had rejected (proposal 26954064 ended Approved). The API allows approve after reject. The agent must never act on a proposal that is no longer in its pending state.
- Read a proposal's status with `GET /odata/proposals?$filter=Id eq {id}` (`Status.Primary`: Approved, Rejected, ...). `GET /proposals/{id}` returns 500.

## Locations list (B-43, verified 2026-10-26)
`GET /odata/locations?$select=Id,SubscriberId,StoreId,Name,Latitude,Longitude,TimeZoneIanaName,Status,City,State&$top=50&$skip=N&$orderby=StoreId` returns 200 with `{"@odata.context", "value": [...]}`. The Subscriber has 50 locations on SB2 (`$count=true` gives `@odata.count`); `$skip=50` returns an empty `value`. HQ-NYC is `Id 2006964438`. Six locations have no latitude or longitude, so the app refuses to add them. Some time zones look wrong (store "0042 Bancroft" in Walnut Creek, CA is `America/Vancouver`), so check the time zone of each location you add. During the first attempt SB2 returned 500 on every call for a while (a short outage).

## B-40 / B-41 spike: last activity and labels (SB2, read-only, 2026-10-27)
- **Last activity:** every WO carries `UpdatedDate` (v3 GET shows UTC, OData shows the location offset). On a cancelled test WO it moved to the same instant as the cancellation note, so it moves on notes and status changes. Not checked for every activity type (check-in, proposal, invoice).
- **Server-side age filter works:** `GET /odata/workorders?$filter=UpdatedDate lt 2026-10-01T00:00:00Z and Status/Primary eq 'OPEN'&$count=true&$top=50&$select=Id,UpdatedDate,Status`. The SB2 Subscriber has 2646 OPEN WOs not updated since 2026-10-01 (all locations). `GET /odata/locations({locationId})/workorders` narrows to one location, so the sweep can filter to the agent's locations.
- **Labels, read:** a WO has `Labels: [{"Id": 10739, "Label": "regulatory"}]`. A WO with no label shows `[{"Id": 0}]`. OData filters by label name: `$filter=Labels/any(l: l/Label eq 'regulatory')` returns the matches, and an unknown name returns an empty list (so the protect-label filter is safe to build into the query).
- **Labels, write:** the Swagger has no endpoint to add or remove a label on an existing WO. `CreateWoRequest` takes `Labels` (names) and `LabelId` at creation only. Webhook events `WorkOrderLabelAdded` and `WorkOrderLabelDeleted` exist, so users set labels in the ServiceChannel UI. The agent only reads the protect label; it can never set one.
- **Foreign-provider cancel works (verified 2026-10-27):** Subscriber `PUT /workorders/358214917/status` with `{"Status":{"Primary":"COMPLETED","Extended":"CANCELED"},"Note":...}` returned 200 on an OPEN WO held by provider FAHEY REFRIG CO, which the agent has no credentials for. The WO ended Completed / Canceled.
- **Open:** (1) the full list of WO status values (only OPEN, IN PROGRESS and ON HOLD are used as "active" by the clean-up); (2) a short finishing plan needs the WO's provider credentials, so it only applies to WOs assigned to the agent's providers, and everything else can only be cancelled.

- **Accept refused (Prod, 2026-10-27):** `PUT /workorders/{id}/accept` returns 400 / error 904 "Work Order is in status that not allow to perform this action" on idle WOs that are already past acceptance (In Progress and similar). A plan for an existing WO must not start with accept.

- **Invoice payment verified (SB2, 2026-10-27):** Subscriber `POST /invoices/{id}/Payment` with `{"PaymentDate","PaymentNumber","PaymentAmount"}` returned 204 on an APPROVED invoice (180704845, total 320.00); `GET /invoices/{id}` then showed `Status: PAID` and a `Payments[]` entry. Swagger error 1178 covers: only approved invoices, already paid, amount above the invoice total, amount not above zero, date before approval, and "Pay not allowed for this subscriber" (not seen on SB2; unknown on Prod).

## Two technicians on one visit (verified on Prod 2026-10-27, WOs 368258499 and 368258511, cancelled after)
- A second tech (another user of the same provider) can `universalCheckIn` on a WO that is already ON SITE: 200 with its own MechanicId.
- A `universalCheckOut` with PrimaryStatus Completed by the first tech completes the WO. The second tech's check-out then fails with 400 error 921 "Cannot update work order in 'completed' status."
- Working order: first tech out with PrimaryStatus PartsOnOrder, second tech out with Completed. Both return 200 with their MechanicId; the WO ends COMPLETED.

## Decline and reschedule (SB2 spike, 2026-10-28, WOs 367578620/622/661/663, all cancelled)
- **Decline:** `PUT /workorders/{id}/decline` as the Provider, body `{DeclineReasonId, CustomDeclineReason?, Note?}` (reasons 1 Can't make ETA, 2 Trade not serviced, 3 Location not serviced, 4 Not under warranty, 5 Other, 6 NTE too low; Swagger lists no GET for them). Returns 204 with `{DeclineReasonId: 1}` alone.
- **Resolved (Zac, 2026-10-28): the switch is the TRADE's auto-reassign setting in SC admin** (it was on only for DOORS; all three declined WOs in this spike were DOORS). With it off, declines of DOORS, HVAC and General Maintenance WOs all gave `OPEN / DECLINED` with the Provider unchanged (WOs 367578698, 701, 717), and the Subscriber can cancel them (`OPEN/DECLINED` to `COMPLETED/CANCELED`). The subscriber features list (`GET /users/current/subscriberFeatures`) shows `AutoReassignment` and `DeclineHistoryWO` on for SB2 but no `WOMultipleAutoReassign`. Prod trade settings are unknown.
- **SB2 auto-reassigns on decline (trade setting on):** the WO stayed `OPEN` (never `OPEN / DECLINED`) and its Provider changed from SydeTech to "Brad's Demo Co" within 3 seconds, with a new scheduled date about 6 days out. The Swagger text says a decline becomes automatic reassignment when the subscriber's *WOMultipleAutoReassign* flag is on, so that flag is on for the SB2 subscriber. After the decline the WO belongs to a provider the agent has no credentials for, so its plan must end. Whether Prod's subscriber has the flag is unknown.
- **`Note` on decline fails:** a body with `Note` returns 400 error 501 "Failed to add work order note", yet the decline and reassignment still happened. Send the reason id only.
- **Reschedule:** `PUT /workorders/{id}/scheduledate?rescheduleReasonCode=1` as the Provider, body `{Value: "2026-11-05T11:09:00", Actor}` returns 200 `{id}`; the scheduled date moved 2 days later and the status was unchanged. Reasons: `GET /subscribers/{subscriberId}/workOrderRescheduleReasons` (1 [NONE], 6 Updating to original scheduled date, 7 Subscriber corporate requested, 8 Weather, 10 Provider awaiting parts, 11 Area inaccessible, 12 Provider scheduling conflict, 13 Provider equipment issues, 14 Subscriber store manager requested). Needs the `WorkOrderScheduledDateChange` permission; the SB2 Provider user has it.
- **Reassign:** `PUT /workorders/{id}/reassign` (subscriber or provider; reasons `GET /workorders/reassign/reasons`; provider lookup `GET /workorders/providerforreassignment`). Not exercised yet.
- **End-to-end through the agent (SB2, 2026-10-28):** a decline plan on HVAC WO 367578768 ran `decline` (OPEN / DECLINED, provider unchanged) then the Subscriber `cancel` (COMPLETED / CANCELED). A reschedule plan on General Maintenance WO 367578760 was created with the original date (2026-10-30), `accept`, then `reschedule` moved it to 2026-11-04 with reason code 12 and a provider note; status became IN PROGRESS / DISPATCH CONFIRMED after the accept. Both WOs were cancelled afterwards.

## Reassign (B-20 spike, SB2, 2026-10-28, WOs 367579857 and 367579859, both cancelled after)
- `PUT /workorders/{id}/reassign` as the Subscriber, body `{"ProviderId": <int>, "ReasonId": <int>}`. Success returns `{"id": <wo id>}`. The WO stays OPEN and `Provider.Id` changes at once. A `Note` field is ignored.
- Checks, in the order they fire: reason first (`Invalid WO reassignment reason` with a missing or unknown ReasonId), then WO status (`Invalid work order status` on a cancelled WO), then the provider (`Invalid provider`), then the contract (`Contract is required for this operation`).
- The target provider needs a contract for the WO's trade at its location. The target held a DOORS contract only, so a General Maintenance WO failed with the contract error and a DOORS WO succeeded. Find eligible targets with `GET /contracts?locationDbId=&providerId=&trade=` (an empty `Contracts` list means no). Trade names must match exactly (`DOORS`, not `DOOR` or `DOOR/LOCK`; a wrong name returns `Trade not found`).
- `GET /workorders/reassign/reasons` returns `[{Id, Name, Value}]`: 1 Trade not serviced, 2 Location not serviced, 3 Can`t make ETA, 4 HVAC Monitor, 5 Not Under Warranty, 6 Energy Monitor, 7 Assigned to Facilities Manager, 8 Assigned to Vendor, 9 Landlord/Mall Issue, 10 Assigned to Corporate, 11 Assigned to Construction, 12 Weather, and more.
- `GET /workorders/providerforreassignment` was not found to list providers: with `locationId` and `tradeId` it returned the priority list, and with a WO id it fails with a routing clash. Use `/contracts` instead.
- Live, through the agent (SB2, 2026-10-29, WO 367579886, DOORS at HQ-NYC): the Provider declined, the `reassign` step looked up contracts for each other provider connection, `PUT /reassign` returned 200, and the new provider's user then accepted the WO with `PUT /accept` (200). A reassigned WO stays OPEN and the new provider accepts it normally, so a fresh plan starting with an accept is right.
- The WO's saved context may not hold the provider (routing is by contract rank), so the step reads `Provider.Id` from `GET /workorders/{id}`. Without that it picked the current provider and got 400 `Invalid provider id` (ErrorCode 101) for reassigning to the provider already on the WO.
- Reassign after check-in (SB2, 2026-10-29, WO 367579886): a WO IN PROGRESS / ON SITE reassigns with 200. The provider changes and the WO returns to OPEN with an empty extended status, so the new provider accepts and visits from scratch. Nothing in the API stops it, so the handler works from any point in a plan.
- No-show (SB2, 2026-10-29, WO 367624710): the provider accepted and never checked in. A Subscriber note, then `PUT /reassign` (reason 3) returned 200, and the new provider accepted the WO.

## B-39 follow-up: what a live WO read exposes (SB2, 2026-10-29, WO 367624710)
- `GET /workorders/{id}` carries `ScheduledDate` (UTC, `Z`), `Nte`, `Priority` ("Normal"), `Provider.Id` and `Status.Primary`/`Extended`, enough to notice a reschedule, an NTE or priority edit, a provider change and a status the plan does not know.
- A provider reschedule (`PUT /scheduledate`, reason 12) moved `ScheduledDate` and the agent shifted the pending visit steps on the next write step; a check-in that came due was held back until its new time. The NTE and priority edits were not exercised live, only read.

## B-12 spike: invoice line items and validation (SB2, 2026-10-29, WO 367625039, DOORS, NTE 500)
- **Line-item body** (from the developer guide, verified): `POST /invoices` with `InvoiceNumber, WoIdentifier, InvoiceDate, InvoiceTotal, InvoiceAmountsDetails{LaborAmount, MaterialAmount, ...}`, `Labors[{SkillLevel:"2", LaborType:"1", NumOfTech:"1", HourlyRate, Hours, Amount}]`, `Materials[{Description, PartNum, UnitType:"7", UnitPrice, Quantity, Amount}]` returned 201 `{Id}`. A labor line without `SkillLevel` fails with 400 error 1194 "Invalid Labor Skill Level" (every guess at other field names gave the same error). SkillLevel 1 and 2 and LaborType 1 and UnitType 7 are the only values seen in the guide; the full lists were not found.
- **The API checks the totals:** `InvoiceTotal` that does not equal labor + material + travel + freight + other + tax returns 1103 "Invalid Total". A total above the WO's NTE returns 1104 "Invoice Total > NTE 500.0000". So an over-NTE invoice cannot be created at all; the real route is a proposal (already built) or the Subscriber raising the NTE first.
- **One invoice per WO:** while any invoice exists in OPEN or APPROVED, a second `POST /invoices` returns 1105 "Invoice exists" (a negative total or a credit memo too). After a reject, a new invoice with a new number is accepted. So a partial invoice followed by a balance invoice is not possible, and a credit memo cannot be a second invoice on the same WO. Not verified: negative lines inside a single invoice (the Subscriber has `IsInvoiceNegativeFeatureEnabled`).
- **WO state:** the create needs the WO COMPLETED with an empty or CONFIRMED extended status; an IN PROGRESS WO returns 904 "Invalid State".
- **The API computes the rate flags:** `GET /invoices/{id}` shows per labor line `AgreedRate` and `IsRateDiscrepancy`, and on the invoice `WithMismatchedRates`. An invoice billed at 100.00 an hour against an agreed 4.00 came back `WithMismatchedRates: true`, line `IsRateDiscrepancy: true`. Resubmitted at 4.00 (new number) the flags were false. Materials carry `IsMarkUpDiscrepancy` and `IsPartPriceDiscrepancy`. The agreed rate is only visible after the invoice exists (read it from the rejected invoice's `Labors[].AgreedRate`).
- **Reject:** `PUT /invoices/{id}/reject?comments=&isNotifyProvider=true` returns 204 and Status REJECTED. An extra `reasonId` param was accepted but nothing on the invoice shows it (`DisputeReason` stays empty). Reasons list: `GET /invoices/{sub}/InvoiceRejectionReasons` gives 1 Work order not invoiceable, 2 Invoice requires correction, 3 Other.
- **Not checked by the API:** hours billed against time on site. Nothing compared the 2 billed hours with the check-in and check-out times, so that flag would be the agent's own.

- **COMPLETED/NO CHARGE (SB2, 2026-10-29, WO 359213720):** Subscriber `PUT /workorders/{id}/status {Status:{Primary:COMPLETED, Extended:"NO CHARGE"}, Note}` returns 200 ("changed from COMPLETED/CONFIRMED to COMPLETED/NO CHARGE") on a WO with Nte 0. Such a WO shows `Status.CanCreateInvoice: false`, and an invoice POST returns 1104 "Invoice Total > NTE 0.0000".

- **Hand-made WO pickup (SB2, 2026-10-29, B-51):** `GET /odata/locations({dbId})/workorders?$filter=CreatedDate gt <utc> and (Status/Primary eq 'OPEN' or ...)&$expand=Provider($select=Id)&$select=Id,Trade` works and returns the provider id. `GET /workorders/{id}` has no `CreatedDate` (it has `CallDate`). A fresh WO is `OPEN` with `Extended` empty; after the Provider accepts it is `IN PROGRESS` / `DISPATCH CONFIRMED`. So the plan adds an accept step only for `OPEN`.

## Checklists spike (B-22, SB2, 2026-10-29, verified)

- Definitions: `GET /checklists/detail` with `tradeName` or `tradeid`, optional `categoryName`, `storeId` or `locationId`. A Provider must add `subscriberId` (2014917582 on SB2). A checklist is tied to a trade (and optionally a category): with no checklist for the WO's trade at the location, every submit fails with 503 "active checklist ... is not found". Zac created checklist 2457 "Test" for Doors at HQ-NYC, which made submits work. No create endpoint exists, so a checklist is set up in the ServiceChannel UI.
- Read: `GET /workorders/{id}/checklists-responses` returns `{"Responses": [...]}` (each with question, selected option, answer, pictures).
- Submit: `POST /checklists/CheckListResponse`, multipart/form-data. Part `CheckListResponseRequest` (JSON, content type application/json) holds `CheckListQuestionID`, `ProviderID`, `TechnicianID`, `EntityID` (WO id), `Attempt`, and `Answer`. A Selector sends `CheckListQuestionOptionID` and no `Answer`. A picture is a second part named `file`. `ScApp.call` is JSON only, so a build needs a multipart path.
- Verified on WO 367625663 (Doors, IN PROGRESS, as the Provider): selector 201, text 201, numeric 201, acknowledgement 201 with `"on"`, picture question 201 with a PNG in `file` (without it: 503 "The picture is required!").
- Acknowledgement accepts `on`; `"yes"` returned the misleading 503 "checklist ... not found", so send `on`.
- A question can be answered once per `Attempt` (503 "already been answered for this attempt number"). `Attempt` is the visit number.
- `TechnicianID` 0 gives 503 "Whether TechnicianId or AuthUserId must be specified"; any nonzero value is accepted (1 worked), and our users have no stored `sc_user_id`.
- ServiceChannel engineering (2026-10-31): a response may carry either `AuthUserId` or `TechnicianID`. The same team says an unanswered `AnswerRequired` question blocks *submitting the checklist*, not the check-out. The login throttle cleared on 2026-11-01. The agent now reads the answering user's id from `GET /users/current/profile` (verified on SB2 2026-11-01: the body is `{"UserProfile": {"UserId", "AuthUserId", "ProviderId", ...}}`, and `AuthUserId` is the one to send; `UserId` is a different number), stores it in `users.sc_user_id` and sends `AuthUserID`; with no id it still sends `TechnicianID` 1.
- Text answers come back lowercased on the first letter ("Door closer" became "door closer").
- Question types: 0 acknowledgement (maybe with a URL), 1 selector, 2 text, 4 numeric. `PictureFlag` 2 means a picture is required. `AnswerRequired`, `CheckListTimingType` 1 or 2.
- Checklists with `DisplayForEachAsset` (such as 2380 Asset Transfer) are per asset. The flag is on the checklist object, not on its questions (SB2 2026-12-14: list 2380 has `DisplayForEachAsset` true, its questions do not; each question has `AssetTypeIds`, empty here). See the 2026-12-14 section below.
- Built into `check_out` (2026-10-30) and run live on SB2 on a new Doors WO (accept, check-in, then check-out): `GET /checklists/detail` 200 (the Subscriber id comes from our location row), five answers 201 (acknowledgement, selector, text, numeric, text with a JPEG), then `universalCheckOut` 200. The read-back showed all five with `TechnicianId` 1, and the picture answer carried a `Pictures` entry. The answers went in while the WO was IN PROGRESS, before the check-out. A WO already COMPLETED is not tested for submits.
- Not tested: completing a WO with unanswered required questions (whether check-out is blocked), a Subscriber submitting, Prod.

## Attachments spike (2026-10-30, SB2, B-52 and B-53)

- WO attachment: `POST /workorders/{id}/attachments`, multipart. Part `AddAttachmentsRequest` (JSON `{"Attachments": [{"Name", "Description", "Type": 1, "MediaType": "image/jpeg"}]}`, `Type` 1 = File) plus part `file`. Verified as the Subscriber on WO 367650747 (already COMPLETED): 200 with `{"Attachments": [{"Id", "Name", "Path", "Url"}]}`. The API also creates a note for the attachment (the read-back shows a `NoteId`). Read back with `GET /odata/workorders({id})/attachments`.
- Note attachment: `POST /workorders/{id}/notes/{noteId}/attachments`, multipart. The `AddAttachmentsRequest` part is a JSON array here (not an object), plus part `file`. Verified as the Provider: 200 `{"ids": [393741395], "warning": "Failed to upload attachment(s): ''"}`. The warning is empty text and the attachment is present, so treat the `ids` list as success. Read back with `GET /odata/workorders({id})/notes({noteId})/attachments`.
- `POST /workorders/{id}/notes` returns `{"id": <noteId>, "documentId": ...}`. The key is lowercase `id`.
- Error 916 "At least one attachment required to create this WorkOrder" (400 on `POST /workorders`, Prod ZW123, 2026-11-07, 3 times): the issue list marks the problem `RequireAttachment: "required"` (7 issues on the HQ-NYC and ZW123 list, the same list for both). Not an account setting. `CreateWoRequest.IgnoreAttachmentsRequiredFlag: true` skips the check (confirmed on SB2, 2026-11-08); `Attachments` takes only a path to an already-uploaded file, so a photo cannot ride the create. 0.20.9 sends the flag for those issues and posts the before photo after the create.
- WO create (`CreateWoRequest`) has an `Attachments` field, not exercised. The simpler route for B-52 is create the WO, then post the attachment to its new id.
- Not tested: the Provider posting to `/workorders/{id}/attachments`, Production, and whether attachments are refused on a CLOSED or cancelled WO.

- Built and run live on SB2 (2026-10-30, WO 367651266, Doors): `Creator.create` posted the before photo (201), then accept, check-in and check-out ran through the handlers, and the closing note (201) took its after photo (201). The read-back showed both attachments, `door-storefront-panic-bar_before.jpg` and `_after.jpg`, from one set, on two different notes.

## Checklist user id and the evening payment error (SB2, 2026-11-01)
- `GET /users/current/profile` returns `{"UserProfile": {"UserId", "AuthUserId", "ProviderId", ...}}`. Sending `AuthUserID` (the `AuthUserId` value) on `POST /checklists/CheckListResponse` was accepted (201, 11 of 11 answers on WO 368819721). `GET /workorders/{id}/checklists-responses` then shows each answer with `CreatedBy` (the `UserId`) and a `TechnicianId` that ServiceChannel filled in itself (117757 for AuthUserId 278015).
- Required question left open (SB2, 2026-11-01, WO 368819732, Doors, 11 questions, 8 required, none answered): check-in and check-out both returned 200 and `GET /workorders/{id}/checklists-responses` stayed empty. So an open required question does not block check-out, as engineering said. The agent audits any it cannot answer as `checklist_required_open`. `techniciansAssigned` and `checklistFailureState` return 504 "API call rejected by security permissions" for these apps, so what a still-open checklist blocks later cannot be read through the API.
- `POST /invoices/{id}/Payment` returned 400 error 1178 "Invoice cannot be paid before invoice dates" for an invoice posted after 7 PM US Eastern (after midnight UTC). `InvoiceDate` is sent as a UTC timestamp and ServiceChannel keeps its date, so the invoice came out dated the next day (`InvoiceDate` 2026-11-02T00:00:00-05:00 for an invoice posted 2026-11-01 20:03 ET), and a payment dated now (or a day earlier) was refused. A payment dated a day later was accepted. Fix (2026-11-01): the payment is dated no earlier than the `InvoiceDate` read back from the invoice. Verified on SB2 at 8:05 PM ET with `scripts/live_sb2.py` (204 on the payment, PASS).

## B-25 spike: star ratings and rework (SB2, 2026-11-01)

- `POST /feedbacks/workorders/{id}` (Subscriber) works only while the WO is COMPLETED / PENDING CONFIRMATION. After CONFIRMED it returns 500 `{"ErrorCodes":[501],"ErrorMessage":"Invalid WorkOrder status"}`. Body: `Answer` ("satisfactory" or "unsatisfactory"), `StarScore` 1-5, `Comment` (required when unsatisfactory or the score is under 3), `LocationId` (location db id), `SubscriberId`, optional `SetupId`.
- Unsatisfactory plus comment: the WO becomes IN PROGRESS / UNSATISFACTORY. Satisfactory plus 5 stars: COMPLETED / CONFIRMED (it replaces the review status call). Satisfactory plus 2 stars plus comment: IN PROGRESS / UNSATISFACTORY.
- `POST /workorders/{id}/feedback` accepts a score at any status but changes no status, and `GET /workorders/feedback/list` returned nothing. Not used.
- Rework needs no new provider calls: check-in (visit 2) gives IN PROGRESS / ON SITE, the final check-out gives COMPLETED / PENDING CONFIRMATION, and a second review confirms. Verified end to end on SB2 through the real handlers.


## B-23 and B-24 spike: assets on work orders (SB2, 2026-11-02)

- `GET /assets?locationId={db_id}` (any role) returns `{"Assets": [...]}`. Each asset has `Id`, `Tag`, `Trade`, `TradeId`, `Type`, `AssetTypeId`, `Active`, `StoreId`, `LocationId`, `Condition`. HQ-NYC on SB2 has only 2 assets: Pizza Oven (KITCHEN EQUIPMENT) and Monitor (ELECTRICAL); neither is a trade our provider holds on SB2. `GET /assettypes` lists the subscriber's asset types. `/odata/assets`, `/odata/locations({id})/assets` and `/locations/{id}/assets` do not work (500 "Multiple actions were found", or 404).
- **Create with an asset (B-23):** a top-level `AssetId` in the `POST /workorders` body attaches the asset. Verified: WO 368856118 read back with `AssetCount` 1 and the asset Id. `Assets: [{Id}]`, `AssetIds: [id]` and `IssueRequestInfo.AssetId` were accepted without error and silently ignored (`AssetCount` 0).
- The trade of the asset does not have to match the WO: a KITCHEN EQUIPMENT Pizza Oven attached to an ELECTRICAL WO. The WO and asset needed no other link.
- Read back: `GET /odata/workorders({id})?$select=Id,AssetCount&$expand=Assets($select=Id)` as Subscriber. With `$select=Id,Tag,Type,Trade` on the expanded asset, Tag, Type and Trade came back null; only Id is reliable. The Provider gets 404 "WorkOrder not found" on the odata path.
- **Attach after create (B-24), endpoint found, body not found:** Zac gave `/assets/workorders/attachassets`. Only `PUT` reaches the handler. `POST` returns 500 "Multiple actions were found" (it collides with `AssociateAssetCode`). `PUT` with an object body returns 500 error 501 "Unspecified error". `PUT` with a **list** body returns 200 and an empty body, for any property names tried (`WorkOrderId`/`AssetId`, `AssetIds`, `WorkorderId`, `WoId`, `Id`, plus `LocationId`/`SubscriberId`), as Provider and as Subscriber. In every case `AssetCount` stayed 0, so the call is a silent no-op: a 200 proves nothing here. Tried on WO 368856120 (Doors, owned by provider 2000078685, accepted) with the Pizza Oven and with a new Doors asset (10889508), so trade mismatch is not the cause. Earlier probes of 12 other paths and verbs failed (404, or 400 UnsupportedApiVersion for PUT/PATCH on `/workorders/{id}`). Still needed: the request schema for this endpoint from Swagger, and whether provider asset editing is enabled on SB2.
- Rule from Zac (2026-11-02): to attach an asset to a WO, the location must have an asset associated with that WO's trade. The Doors test asset 10889508 (type 22414 "door test", primary trade DOORS) was attached to a Doors WO and `AssetCount` still read 0, but its stored `Trade` was not checked before SB2 started returning 500 on all reads (gateway-style `{"statusCode":500,...}`, every WO, odata and plain). SB2 recovered after about 40 minutes. Checked: asset 10889508 stores `Trade` DOORS, `TradeId` 112196, `Active` true, which equals the WO's trade (DOORS 112196). The `PUT` with a list body still attaches nothing (`AssetCount` 0), so a matching trade alone does not make it work. Still open: request schema and any SB2 permission.
- **B-24 solved (2026-11-02), from the Swagger spec** (`https://developer.servicechannel.com/api/docs?name=ServiceAutomation`; the Swagger page lists specs by name and the JSON is at that URL, no login). The list body above was the wrong shape.
  - `PUT /assets/workorders/{workorderId}/attach` with `{"AssetId": n}` attaches one asset, or replaces the one asset already there. Verified as Subscriber on SB2: DOORS WO 368856120 and Doors asset 10889508 returned `{"AssetId": 10889508, "ValidationRequired": true, "AssetValidated": false}` and the WO then read back `Asset.Id` 10889508. Spec rules: the WO and asset must share trade and location (400 error 502 otherwise), the same asset twice gives 403 error 100, it cannot be used when the WO has more than one asset, and a leak WO is refused (403 error 100).
  - **Provider attach verified (2026-11-03, SB2):** a provider user of the WO's provider called `PUT /assets/workorders/368876017/attach` with `{"AssetId": 10889548}` (HVAC WO, seeded RTU `HQNYC-RTU-02`, same location) and got `{"AssetId": 10889548, "ValidationRequired": true, "AssetValidated": false}`. The WO then read back the asset. A second attach of the same asset gives 403 error 100 "already assigned". A provider user of a different provider gets 404 "Work order is not found" (error 502), so the call must use a user of the WO's provider.
  - `PUT /assets/workorders/attachassets` and `/setupassets` take `{"RecId": <workorder id>, "Assets": {"<assetId>": true}}` (a map of asset id to boolean), and need the *MultipleAssetsPerWorkOrder* feature flag. `attachassets` keeps assets already attached; `setupassets` replaces them. Sent as `{"RecId": 368856120, "Assets": {"10889508": true}}` it returned 200 with an empty body, but the asset was already attached, so it is not shown to work or to need the flag. Not yet run on an empty WO.
  - Also in the spec: `POST /assets/BulkAddAssetToWo` (list of `{WorkOrderId, AssetId, ReplaceEquipment}`) and `POST /assets/workorders/removeassets`. `PUT /assets/workorders/{workorderId}/detach` detaches one.
  - Not tested: the attach call as Provider. Trade matching is a spec rule, so earlier "no trade match needed" for create-time `AssetId` stays a create-only observation.
- `POST /assets` (Subscriber) creates an asset: needs `LocationId`, `StoreId`, `Tag`, `AssetTypeId`, `BrandId` plus `Manufacturer` (without a brand: 400 error 503 "Brand (Manufacturer) is empty"). It returns `{"Id": ...}`. SB2 Doors asset types: 17572 "xoi", 22414 "door test".
- Gotcha: a `GET /workorders/{id}` or `/accept` by a provider user who does not own the WO returns "Work order is not found" (error 502). Pick the user by the WO's provider id.
- Test data left on SB2 (not cleaned up): WOs 368856116 to 368856120 and assets 10889508 (tag DOOR-TEST-1, Doors, HQ-NYC) and 10889537 (tag HQNYC-RTU-01, RTU, HQ-NYC), and asset type 38779 ("LED Light Fixture", Electrical). Asset create/update findings: see `docs/asset-seeding-research.md`, "SB2 write probes".

## Which dashboard a WO create uses (SB2 spike, 2026-11-03)
- `POST /workorders` resolves the issue on the token user's active dashboard. `IssueListHeaderId` does not override it: with dashboard 2751 selected and active, an item only on dashboard 3151 (`Minni Split`) failed with 502 "Cannot find issue choice" even with 3151's header id. `GET /issuelist/issuechoice` (read-only) follows the same active dashboard; the NTE it returns shows which list is served.
- A dashboard change on the user can take a few minutes to reach `issuechoice`.
- Leaving out `IssueRequestInfo`, `IssueListHeaderId` and `ProblemCode` creates an OPEN WO (WO 368877480) with trade, category, priority, NTE and the contracted provider as sent. `ProblemCode` comes back empty. Leaving out only `IssueListHeaderId` still fails with 502.

## Reading the user's active dashboard (SB2 spike, 2026-11-05)
- `GET /users/current/profile` returns `UserProfile.DefaultScUserSetupId` and `UserProfile.Dashboards` (`[{SetupId, Name, DashDescription, IsDeleted}]`). On SB2 the ProductTeam user had `DefaultScUserSetupId` 2752 ("PM Expert Dashboard") and dashboards 2751 "PM Store Dashboard", 2752, 3151 "Asset Dashboard". Likely the user's active dashboard; the create-time match against `issuechoice` is still the proof.
- `GET /api/subscribers/{sid}/issuelist/headers` maps each dashboard to its issue list: `DashboardId` 2751 and 2752 both use header 114698 `SCActivityAgentIssueList.xlsx`; 3151 uses 110058 `Asset Dashboard 61526.xlsx` (the old hotel/demo list).
- 404 on SB2: `storedashboards`, `storedashboards/current`, `storedashboards/current/issuelist`, `issuelist`, `issuelist/current`, `issuelist/active`. `storedashboards/2751/issuelist/fields` returns 200 with an empty list.

## Refrigerant assets (SB2 and Production, 2026-11-06)
- Reproduced on SB2 (WO 368962716, RTU asset 10889548): accept, check-in, `universalCheckOut` {PrimaryStatus Completed} all return 200, then `GET /workorders/{id}` shows Status COMPLETED / PENDING REFRIGERANT USE with `CanCreateInvoice` false. `Asset.UsesRefrigerant` and `Equipment.UsesRefrigerant` are 1.
- Subscriber `PUT /workorders/{id}/status` {COMPLETED/CONFIRMED} returns 400 error 940 "The 'RefrigerantWasUsed' option should be set to 'Yes' or 'No'". Adding `RefrigerantWasUsed` ("No", false) at the top level or inside Status, as Subscriber or Provider, gives the same 940. `POST /invoices` returns 400 error 904 "Invalid State (COMPLETED/PENDING REFRIGERANT USE)".
- GET `/workorders/{id}/refrigerant`, `/refrigerants`, `/refrigerantusage` and `/refrigerant/workorders/{id}` are 404.
- Tried 2026-11-06 once SB2 was back (WOs 368962717 and 368962718): `RefrigerantWasUsed` "No" and `false` on `universalCheckOut` both return 200 and are ignored; the WO still ends COMPLETED / PENDING REFRIGERANT USE. No swagger document is reachable by URL, so a refrigerant endpoint, if one exists, is unknown. ServiceChannel's help says the usage is recorded in Provider Automation (Enter Refrigerant Usage) or the Provider app. Ask a ServiceChannel rep for the endpoint.
## Rank 1 and routing disagree (Production, 2026-11-06)
- ZW123 (db id 2007339993) has HVAC contracts 1455103990 (AHS Services Co, provider 2000136066) and 1643098019 (GriffCo, 2000000677). `GetPrimaryRankedProviderLocations` lists ZW123 for GriffCo, yet WOs 369383858 and 369403348 were created with `Provider.Id` 2000136066. GriffCo's user got 502 "Work order is not found!" on `PUT /accept`. A GM WO at the same location went to GriffCo and worked.
- The agent has no credentials for AHS, so its rank could not be read. After a create, `GET /workorders/{id}` is the only reliable source for the provider.
- 2026-11-06 follow-up: `GET /assets/10889548` (RTU) has `UsesRefrigerant`, `HasLeakDetector`, `IsLeakDetector` and no charge, refrigerant type or leak field; `/assets/{id}/refrigerant`, `/charge` and `/leakrecords` are 404. Asset type 14050 carries `RefrigerantPurposeId` and `RefrigerantPurposeName`. ServiceChannel help: a leak record belongs to a WO and its refrigerant assets, is entered through Enter Refrigerant Usage, and the asset's initial charge is the baseline for leak rates. After Zac updated the record on SB2 WO 368962716 in the UI, the WO still read COMPLETED / PENDING REFRIGERANT USE and no new note appeared, so the right flow is not yet known. Probing guessed paths on SB2 hangs about 60 seconds and returns 500 (not an outage; known paths answer in about 2 seconds). On hold until Zac has help with the setup, then capture the calls from the UI.

- 2026-11-07 (Prod): `GET /users/current/profile` also returns `UserProfile.Limits` with `InvoiceLimit`, `NteLimit` and `ProposalLimit`, each `{"Amount", "CurrencyId"}`. ProductTeam had 100000 for all three; jhef123 had 0, and every `PUT /invoices/{id}/approve` by jhef123 returned 403 `{"ErrorCode":100,"ErrorMessage":"Invoice Amount exceeds user Limit"}`. So 0 means cannot approve, not unlimited.

## RT spike on SB2 (2026-11-27, WOs 370471098, 370471100, 370471101; asset 10891287, type RTU, HQ-NYC)
- Earlier test WOs (368962716 to 368962718, and recent ones in the SB2 instance database) and asset 10889548 now return 404. SB2 data was apparently refreshed (cause not confirmed). RTU assets at HQ-NYC are now 10891287 to 10891289.
- Reproduced: accept, check-in, `universalCheckOut` ends in COMPLETED / PENDING REFRIGERANT USE. Control without an answer: Subscriber review returns 400 error 940.
- `PUT /workorders/{id}/UpdateWorkOrderLeakInspectionInfo?refrigerantWasUsed=false&leakWasDetected=false`: Provider user gets 403 error 804. Subscriber user gets 200 with an empty body.
- Prevention (verified once): Subscriber answer while ON SITE, before check-out, gives COMPLETED / PENDING CONFIRMATION; review succeeds.
- Recovery (verified once): after PENDING, the Subscriber answer returns 200 but Status does NOT change. The Subscriber review then succeeds (PENDING REFRIGERANT USE to CONFIRMED) and Provider `POST /invoices` returns 200 (WO 370471098, invoice 182250398). Do not use a status re-read to decide whether recovery worked; retry the blocked call. Invoice approval was not tested.
- Answer `true,false` without parts: 200, status stays PENDING REFRIGERANT USE.
- Check-in on an HVAC WO with the RTU attached succeeded with no technician certificate (CTools `topranked` 204, `validatebytrade?Trade=HVAC` false). The asset has no `AssetRefrigerant` block, so this does not test Jim's full gate condition.
- `GET /assets/{id}` with `$expand` or `expand=AssetRefrigerant` returned no `AssetRefrigerant` key for 10891287 (`UsesRefrigerant` 1).
- CTools (`https://sb2ctoolsapi.servicechannel.com`, swagger at `/swagger/v1/swagger.json`): the v3 OAuth bearer gets 401. A JWT from `POST https://sb2login.servicechannel.com/jwt/token` (Basic client auth, form username and password) works for the Provider user. The Subscriber user has no CTools profile (errors 21001, 21002). Certificate trades: 1 HVAC, 2 Refrigeration; levels 1 to 4.
- The ServiceAutomation swagger (top of this file) documents `bulkPartUsage` (`AddItems[]` with `AssetId`, `RecId` = WO id). Lookups that work: `/refrigeranttracking/RefrigerantTypes?subscriberId=`, `/refrigeranttracking/{subscriberId}/GetRefrigerantUseReasonCodes`, `/refrigeranttracking/LeakVerificationMethods`, `/refrigeranttracking/{locationId}/GetRefrigerantSettings` (`ComplianceAcknowledgmentForAllLeaksRefrigerantUse` true on this subscriber), `/refrigeranttracking/isRefrigerantTrackingAvailable/{locationId}` (true for HQ-NYC).
- `bulkPartUsage` for a vendor-supplied refrigerant part on 10891287: 400 error 3215 "Asset doesn't contain charge." Leak event creation is therefore untested. The swagger lists `SaveRefrigerationDetails`, `addUpdateRefrigerationDetails` and `createChargeHistory` under `/refrigeranttracking`; none tried.
- Not tried: `markRefrigerantUse` (listed in swagger).
- Charge setup (2026-11-27, test data on asset 10891287): `POST /refrigeranttracking/addUpdateRefrigerationDetails?equipmentId={assetId}` as Subscriber returns 200 with `AssetId`, `RefrigerantUsageType`, `PartNumberId` (a `RefrigerantTypes` InventoryId), `CurrentCharge`, `EffectiveChargeDate`, `ProcessCharge` "Create". It required `RackTypeId` and `RackId` even for a unit that is not on a rack. Sent usage type 3 and charge description 3, but the response showed 0 for both. `GET /assets/{id}?$expand=AssetRefrigerant` then returns the block.
- With the charge set, `bulkPartUsage` gets past 3215 and returns 400 "Subscriber does not have Parts Usage access" as both Subscriber and Provider. This looks like a subscriber account setting; the refrigerant-used and leak-event paths stay untested.
- Certificate gate: with the charged asset, an HVAC check-in with no technician certificate still succeeded (WO 370471151). The rule is not enforced for this SB2 subscriber and provider.
- Agent handlers on the charged asset: prevention (WO 370471151) and recovery (WO 370471152) both reached `POST /invoices` 201 (invoices 182250400, 182250401). Invoice approval not tested.
- No asset needed (2026-11-27, HVAC WOs at HQ-NYC, `AssetCount` 0): plain check-out (WO 370471171) ends PENDING REFRIGERANT USE and review returns 940. With the Subscriber answer first (WO 370471172) it ends PENDING CONFIRMATION and review returns 200.
- Attach while ON SITE (2026-11-27, WO 370471185, no asset): Provider `PUT /assets/workorders/{id}/attach` 200, then answer, check-out (PENDING CONFIRMATION) and review (CONFIRMED). Afterwards `GET /workorders/{id}` shows `Asset.Id` but `AssetCount` is still 0, so `AssetCount` alone does not prove a WO has no asset.
- Production (2026-11-27, WO 371532011, checked out 2026-11-24): answer 204, review 400 error 921 "Cannot update work order in 'completed' status."; status unchanged. Cause unknown. Of 19 held HVAC WOs read at HQ-NYC, 14 had Source PM and 5 were API-created; all had `AssetCount` 0.
- Production (2026-11-27, WO 371638863, stuck): the agent's Subscriber answer returned 204 and the review 200; live status COMPLETED / CONFIRMED.

## Demo cleanup spike, Phase 0 reads (Production, 2026-11-27, GET only)
Subscriber 2014917582 (the Production instance uses this ID); `/odata/locations` counts 52. "Old" = `CallDate` / `PostedDate` / `CreatedDate` before 2026-07-28.
- **All history is listable with a one-sided filter.** `/odata/workorders?$filter=CallDate lt <4 months ago>` returns records back to 2019-05-29. Adding a lower bound (`CallDate gt <1 year ago>`) limits the result to that range. An upper bound older than about a year (`CallDate lt <366 days ago>`) returns 0, not an error. So never use an old cutoff as the only way to find old records: a cutoff over 12 months returns nothing.
- **Old active WOs: 21,819** (OPEN 15,102, ON HOLD 0, the rest IN PROGRESS by subtraction). 4,857 of them are from the last 12 months. 21,817 had no update in 30 days.
- Old COMPLETED WOs: 360 (the first page was mostly CONFIRMED). PENDING REFRIGERANT USE: 57. PENDING CONFIRMATION: 0 old, 9 of any age. First page of 4-12 months also showed PENDING COMPLIANCE DETAILS.
- Old invoices: 8 OPEN, 0 On Hold (back to 2019). Old proposals: 34 Open, 6 On Hold (back to 2020).
- Links: an invoice row has `WoTrackingNumber`. Proposals support `$expand=WorkOrder`.
- Paging: deep `$skip` is unreliable (21750 timed out at 90 s; 5000 worked). Keyset paging works: `$filter=Id gt <last> and CallDate lt <cutoff> and (...)&$orderby=Id asc`, 1-2 s a page, no overlap between two pages. 50 rows a page, about 437 pages.
- Batched re-read works: `(Id eq a or Id eq b ...) and CallDate lt <cutoff>` returned 25 of 25. 50 per call is untested. Keep a date filter: without one the list covers only 90 days.
- One proposal query timed out once and succeeded on a later run.
- No bulk work order status endpoint found in the swagger (paths searched for bulk, batch, void).
- Not run: the SB2 write tests (changed dates, emails, side effects of rejects, cancel with a pending invoice, MLI invoices), and whether the Subscriber user sees every location (52 counted, not compared with another source).

## Demo cleanup write tests (SB2, 2026-11-27, throwaway WOs 370471818 to 370471821, 370471822, 370471825 to 370471827, 370471833)
All WOs: GENERAL MAINTENANCE at HQ-NYC, created through the API. Subscriber user made every status change and reject.
- **Cancel** (OPEN or IN PROGRESS to COMPLETED/CANCELED): `CompletedDate` becomes the time of the cancel, `UpdatedDate` moves, **NTE changes 500 to 0**, a note is added. `CallDate` and `ScheduledDate` did not change. Expect mass cancels to look like completions dated that day.
- **Confirm from PENDING CONFIRMATION:** `CompletedDate` unchanged.
- **Confirm from blank sub-status or from PENDING COMPLIANCE DETAILS:** both return 200 and end CONFIRMED, but `CompletedDate` is reset to the time of the confirm. Both starting states were set by API on a WO with no real compliance requirement, so a WO held by a real requirement may still refuse.
- `GET /workorders/statuses` lists COMPLETED sub-statuses including blank, PENDING COMPLIANCE DETAILS and OPEN LEAK RECORD.
- **ON HOLD** cannot be set: 400 error 904 "Invalid WorkOrder status". No ON HOLD record exists on SB2, so its cancel is untested.
- **Invoiced WO:** COMPLETED/CANCELED returns 400 error 921 "Cannot update invoiced work order." while the invoice is OPEN. `PUT /invoices/{id}/reject?isNotifyProvider=false` then returns 204. Reject invoices before WOs.
- **Invoice reject** does not change WO status; the WO loses `IsInvoiced` and its `Invoice` block, and `UpdatedDate` moves.
- **Proposal reject** (reason 7, `useProposalAlertEmails=false`) **changes the WO:** IN PROGRESS / WAITING FOR APPROVAL went back to IN PROGRESS / DISPATCH CONFIRMED. A later WO re-check must compare the primary status, not the sub-status or `UpdatedDate`.
- Not tested: MLI invoices, ON HOLD cancel, email delivery (decision 7). Refrigerant hold: see the RT spike above.

## Demo cleanup read-only preview on SB2 (2026-11-28)
- **`LocationId` is 0 on some reads.** `GET /workorders/{id}` and a proposal's `$expand=WorkOrder` returned `LocationId: 0` for the old WOs checked. `/odata/workorders` filtered by Id (`(Id eq a or ...) and CallDate lt <tomorrow>`, `$select=Id,ScheduledDate,LocationId`) returns the correct value, back to 2019. The GET also has `Location` (`Id`, `SubscriberId`, `StoreId`) and `Subscriber` objects. The first version used `LocationId` from the expanded proposal and the invoice's GET, so it skipped every proposal and invoice. It now reads the WO list.
- Full preview: 45.1 minutes, 52 locations, 21,943 WOs (21,866 cancel, 57 refrigerant then confirm, 20 confirm). Estimate 22,878 calls, 38.13 hours, 4 nights. This run came before the fix. A recheck of only the proposal and invoice part, after the fix, listed 28 proposals and 8 invoices. 12 more proposals have no linked WO id and are skipped.
- Invoice `WoTrackingNumber` matches the WO id. The invoices OData list accepts `Id gt` paging and Status 'On Hold'.

## Demo cleanup live run on SB2 through the module (2026-11-28, throwaway records only)
- `scripts/live_sb2_demo_cleanup.py` run: WOs 370506121 and 370506124 cancelled (COMPLETED/CANCELED). WOs 370506122 (blank sub-status) and 370506123 (PENDING COMPLIANCE DETAILS) confirmed. Proposal 27237514 rejected.
- **SB2 auto-approves invoices.** "Auto Approval Process" approved the $50 invoice 182250476 about 4.5 minutes after it was created. That was before the run. The script had listed it as APPROVED, so the reject was sent and returned 400 error 503 "Invalid invoice status". The real preview lists only Open and On Hold invoices. The script now lists invoices as Open.
- Retest (WO 370506137): the invoice list returns `Status` "OPEN" (upper case). Invoice 182250477 was rejected through the module. The approved invoice 182250476, listed as Open, was skipped by the re-read: "status is now APPROVED".

## Gap spikes (SB2, 2026-11-29, throwaway KITCHEN EQUIPMENT REPAIR WOs 370528459 to 370528465 and 370528467 at HQ-NYC)
Open test WOs were unlinked and cancelled. 370528460 stays COMPLETED/CONFIRMED with approved invoice 182250589. The scripts are `spike/gap_*.py`.
- **A person's proposal hold is overturned (B-112).** `PUT /proposals/{id}/onhold` (Subscriber, `Comment`) returns 200. `/odata/proposals` then shows `Status.Primary` "On Hold", and the WO stays IN PROGRESS / WAITING FOR APPROVAL. `assignWO` and `approve` then both return 200: the proposal becomes Approved and the WO PROPOSAL APPROVED. `proposal_decide` stops only for Approved and Rejected, so it would do this. Proposal 27237992.
- **A person's invoice hold is overturned (B-112).** `PUT /invoices/{id}/onhold?comments=` returns 200 and `GET /invoices/{id}` shows "ON HOLD". `approve` then returns 200 and the status is APPROVED (a WO note records "ON HOLD to APPROVED"). `invoice_decide` stops only for APPROVED, PAID and REJECTED. Reject from On Hold, and MLI invoices, were not tried.
- **Create without `CategoryId` works (B-83).** With `CategoryId` left out and `Category` "REPAIR", the WO read back `CategoryId` 14349. With "MAINTENANCE" it read back 14350, so the server resolves the id from the name. `CategoryId` 0 returns 400 error 503 "Invalid category". An unknown name returns 400 error 911 "Invalid 'Category'". `GET /categories` (Subscriber) lists 9 categories. Not tried: Prod, or a problem that really has no CategoryId in the issue list.
- **Linking works (B-27).** `PUT /workorders/{parent}/link?workorderIdToLink={child}` (Subscriber) returns 200. The parent reads `LinkedWorkOrders`, the child `LinkedInWorkOrders`. `PUT /workorders/{parent}/unlink` with `UnlinkAllLinkedWorkorders: true` removes the links. `FollowupWorkOrder: {parent id}` on create also links the new WO as a child. Provider use was not tried.
- **Recall is inconclusive (B-28).** `RecallWorkOrder: {completed WO id}` on create returns a normal OPEN WO. Neither WO showed a recall or link field, the new WO had no notes, and `GET /odata/locations({id})/workorders/Service.GetRecalls()` returned 0 (no date filter sent). Whether the field was stored is unknown. Next: create a recall in the UI, then read both WOs.

## Reject from On Hold, proposals (Production, 2026-12-01, B-112/B-120)
SB2 was down (500 on every call), so this ran on Production with one throwaway record, with Zac's approval. Throwaway KITCHEN EQUIPMENT REPAIR WO 372096052 at HQ-NYC, proposal 27365111, created by the agent's own provider, then the WO was cancelled (COMPLETED/CANCELED).
- `PUT /proposals/{id}/onhold` (Subscriber) returns 200 and `/odata/proposals` shows `Status.Primary` "On Hold".
- **Reject from On Hold works.** `PUT /proposals/{id}/reject` (RejectReasonCodeId 2) returns 200 and the status becomes "Rejected"; the WO stays IN PROGRESS / DISPATCH CONFIRMED. So a decision after a hold can approve or reject.
- Invoices: **reject from On Hold works** (SB2, 2026-12-02, `spike/gap_reject_hold.py`): invoice 182250741 went OPEN, `PUT /invoices/{id}/onhold` returned ON HOLD, `PUT /invoices/{id}/reject` returned REJECTED. The same run repeated the proposal case on SB2 (proposal 27238605: On Hold, then Rejected; WO back to DISPATCH CONFIRMED). Approve from On Hold already works (2026-11-29 SB2).

## Manual-action cases B-112 cannot be set up by API (SB2, 2026-12-02)
`spike/gap_withdraw.py` on WO 370739458, proposal 27238606. Nothing here could be reproduced by API, so the agent's reaction to each is unverified live.
- **Proposal withdrawn: not a real case.** Zac confirmed 2026-12-02 ServiceChannel has no withdraw concept; the Subscriber UI's proposal menu is Edit, On Hold, Approve, Reject, Assign. The probes below found nothing, as expected. `PUT /proposals/{id}/withdraw`, `/cancel` and `/status` return 404 for Provider and Subscriber; `DELETE /proposals/{id}` returns 400 UnsupportedApiVersion (no v3 route). `/odata/proposals` has only Open, Approved, Rejected and On Hold on SB2; filters for Withdrawn, Cancelled, Canceled, Expired, Closed, Pending and Superseded find nothing. A withdrawal may be UI-only, or not exist.
- **WO ON HOLD:** `GET /workorders/statuses` has no ON HOLD at all (OPEN; IN PROGRESS with 7 sub-statuses; COMPLETED with 9). Setting `ON HOLD` as primary returns 400/904 "Invalid WorkOrder status"; as the IN PROGRESS sub-status it returns 904 (Subscriber, no permission) or 403/100 (Provider). Production's old-WO count also shows ON HOLD 0, so a WO On Hold is probably not a real state here.
- **Checklist closed:** no close or reopen endpoint is known; only definitions, responses and the submit call exist (see Checklists spike).
- Unknown proposal statuses already fall through the proposal handler's decide path (only Approved, Rejected and On Hold are read).
- **Checklist answered by a person first (SB2, 2026-12-02, `spike/gap_checklist.py`, WO 370739465, Doors, checked in).** Questions answered once as "the person", then every question in order as the agent. The repeat gets 400 `ErrorCode` 503 "The question has already been answered for this attempt number" and the next question is accepted (201). A picture question with no file also gets 503 ("The picture is required!"). The 503 for no active checklist says "is not found". Before the fix the agent stopped at the first 503 of any kind, so questions after the first already-answered one stayed open (here 7 of 11, required ones included).

- **921 on the No Charge close is per user (Prod, 2026-12-09, WO 372953029).** `PUT /workorders/{id}/status` with `COMPLETED / NO CHARGE` on a COMPLETED WO: `ProductTeam` 200 (57 calls), `jhef123` 400 error 921 "Cannot update work order in 'completed' status." (63 calls). `GET /users/current/profile` for both: same `RoleID`, one store each; `jhef123` has `Roles: []`, `AccountPayableManager: false`, limits NTE 2500 / proposal 2500 / invoice 1000, `FirstTimeUser: true`; `ProductTeam` has 29 role ids (4, 9, 16-19, 22, 23, 25, 26, 28, 29, 33-36, 39, 40, 43-48, 53, 55-57, 59), `AccountPayableManager: true`, limits 100000. Which role id gates the status change is not known. The profile call is flaky (timeout, then 500, then 200 within a few minutes).

## Linked WOs verified live on SB2 (2026-12-14, B-121)
- Incident parent 372972038 (burst pipe): `GET /workorders/{parent}` shows `LinkedWorkOrders` with every child and `LinkedInWorkOrders` empty; a child shows `LinkedInWorkOrders` with the parent. Children carry "Part n of N of the incident on WO {parent}" descriptions. The parent has one listing note from the Subscriber.
- Follow-up pair 372972053 and 372972055: same link fields, the child's description starts "Found on WO {parent}", and the parent has a note naming the child.
- Two processes (a test script and the live SB2 agent) both ran the incident step and made 11 children for a 6-part incident, with two listing notes. Run live checks while the SB2 agent is paused, or expect this.


## B-22 per-asset checklist and B-65 rework spikes (SB2, 2026-12-14)
- `GET /checklists/detail?subscriberId=...` with no trade lists every checklist of the Subscriber: 1145, 1155, 2380 (Asset Transfer, `DisplayForEachAsset` true, questions 35872 selector and 35873 text, both optional), 2453 (Water Damage, Plumbing), 2454 (Door Repair, Doors). With `tradeName` it returns only the checklists attached to that trade (Doors 2454, Plumbing 2453, Electrical 1155; the others none). `assetTypeId` and `assetId` parameters change nothing.
- Checklist 2380 is attached to no trade at HQ-NYC, so it is never active on a WO: on WO 372972099 (Plumbing, an asset attached, checked in) every answer to question 35872 returned 400 error 503 "The active checklist with specified question ... for the specified work order ... is not found", with no extra asset field and with `AssetID`, `AssetId`, `EntityAssetID` or `AssetIds`. The field that names the asset is therefore still unknown. Checklists are set up in the ServiceChannel UI (no create API): attach a per-asset checklist to a trade at HQ-NYC, then probe again.
- The agent used to test `DisplayForEachAsset` on each question, which never matched real data. It now skips a per-asset checklist whole.
- **Rework with a proposal first (B-65, WO 372972099, run through the agent's own handlers):** check-out COMPLETED / PENDING CONFIRMATION, a 1 or 2 star `POST /feedbacks` moves it to IN PROGRESS / UNSATISFACTORY, then the Provider's `CreateProposal` is accepted, the Subscriber links and approves it (Extended PROPOSAL APPROVED), the Provider checks in again (ON SITE), checks out (PENDING CONFIRMATION) and the Subscriber's review confirms (CONFIRMED). No refusals. Test WO 372972099 is left on SB2.

## B-13 spike: repeat issues on one asset (SB2, 2026-12-15, `spike/b13_repeat.py`, WOs 372995893 to 372995895)
- Three Subscriber creates on the same asset (10891275, Electrical Panel, HQ-NYC) with the same issue all succeeded (201, `AssetId` in the body), with no duplicate refusal and no warning beyond the usual "Failed to verify NTE".
- ServiceChannel has no repeat marker in the API. `GET /workorders/{id}` has no repeat, recall or history field (keys: Asset, AssetCount, Equipment, ProblemCode, LinkedWorkOrders, LinkedInWorkOrders, Labels and the usual). OData rejects `IsRepeat`, `RepeatCount` and `AssetId` as WO properties. `/assets/{id}/workorders`, `/assets/{id}/history` and `/workorders/{id}/repeats` are 404. `GET /assets/{id}` has `Condition`, `InstallDate`, `OriginalValue` and no service history.
- So a repeat is only visible as several WOs that carry the same asset, trade and issue, which is what a report groups on. The agent needs no special call: create the WOs with the same `AssetId`, same issue and equipment. The asset id is read back from `Asset.Id` on the WO.
- The three test WOs are OPEN and unassigned to the agent; the SB2 pickup loop will plan them as hand-made WOs.

## B-80 spike: change asset condition after a repair (SB2, 2026-12-15, `spike/b80_asset.py`, asset 10891275 Condition 69)
- `GET /assets/{id}` works for Provider and Subscriber. It has `Condition`, `LastModifiedUseDate`, `LastModifiedUserName`, `IsReplaceEquipment`, `OriginalValue`. No repair or service-history field.
- `PUT /assets/{id}` returns 500 "Multiple actions were found that match the request" for both roles, with any body or query tried (`Condition`, full asset body, `condition=`, `repairStatus=`, `assetTypeId=`). The candidates the server names include `UpdateAsset`, `UpdateAssetTypeInAsset`, `AddAssetsToRequest`, `SetupAssetsForWorkOrder`, `SetupAssetsToWorkRequest` and an `UpdateAssetRepairStatus` (list is cut by the client at 600 characters). The route is ambiguous on our side: the missing piece is whatever tells the server which action we mean (probably a sub-path or a required query name).
- `PATCH /assets/{id}` is 400 UnsupportedApiVersion. `PUT|POST /assets/{id}/condition`, `/lastservice`, `/repairstatus`, `/repair-status`, `/repair`, `/assets/repairstatus`, `/assets/workorders/{wo}/repairstatus|repair|updaterepairstatus` and `/assets/updaterepairstatus` are all 404.
- Condition stayed 69 after every call. Nothing was changed.
- Conclusion: no working write route for asset condition found by guessing. Needs the Swagger path for `UpdateAssetRepairStatus` and `UpdateAsset` (ask ServiceChannel, or read the live Swagger as a logged-in user), not more probing.

## Spikes for B-15, B-26, B-04, B-29, B-30, B-68, B-32 (SB2, read-only, 2026-12-18)

Swagger-mined plus GET probes; no writes. Per-item findings and next steps are in `docs/BACKLOG.md`. Key facts: PM WOs carry `Source: PM` and are filterable in OData (7114 on SB2); compliance GET returns 404 until a compliance exists; site audit save and `linkedWorkOrderIds` exist; duplicate check is `POST /subscribers/current/servicerequest/duplicates/open`; asset warranty shape is in `AddAssetRequest.Warranty`; RFP create/assign/proposals exist; no WO UI link in the API.

### B-15 lifecycle spike (SB2, 2026-12-18, WOs 364289967 and 364289976)

Two OPEN `Source=PM` WOs (GENERAL MAINTENANCE, description "test", ScheduledDate 2026-09-20, other teams' locations 0042 Bancroft and 47). As provider SydeTech: `PUT /accept` 200, `validateCheckIn` 200 (IsOutsideAcceptableTimeframe and IsOutsideGeolocation true, not blocking), `universalCheckIn` 200 (MechanicId returned), `validateCheckOut` 200, `universalCheckOut` Completed 200. Both ended `COMPLETED / PENDING CONFIRMATION`, `CanCreateInvoice` false. The standard handler bodies work unchanged on PM WOs. The provider sees 1230 PM WOs on SB2 (16 OPEN, 20 IN PROGRESS). `pickup.py` has no `Source` filter: it skips PM WOs only because they sit at locations the agent has not enabled (and the 7-day age limit). B-15 needs no new endpoints; it needs a planner profile (PM steps, windows from the "Service Window" text) and a location opt-in.

### B-26 compliance spike (SB2, 2026-12-18)

- `PUT /workorders/{id}/compliance` (multipart: JSON part `UpdateWorkOrderComplianceRequest`, optional `file`) only updates an existing compliance record. On completed PM WO 364289967 (no record) every status returned 400/503: `Pass`, `Fail` without a file gives "Invalid compliance attachment for the status"; with a JPEG it gives "WorkOrder compliance has not been found". Same refusal for provider and subscriber tokens, so role is not the gate.
- Statuses: Open, Expired, InvalidDocument, Pass, PassWithRecommendation, Fail, FailWithRemediation (+ ValidFromDate, ValidToDate, RemediationDueDate, Comment). Pass and Fail need an attachment.
- Compliance records are not created by default. In 50 recent WOs one had one: WO 373129461 (PM, HVAC, IN PROGRESS, location 2007560366) with `Status: Open`, 0 history items. No create route found in Swagger, so something about the WO (trade or location compliance setting) creates it.
- The application limit is 40 calls per minute (429 "Request has been throttled"); a 50-WO scan hit it.
- **Answer from Zac (2026-12-18):** compliance WOs are generated from Planned Maintenance Services & Frequencies with the "Compliance" type. Any other WO has no compliance details to add or update. So B-26 only applies to PM WOs from a Compliance-type service; WO 373129461 is one.

### B-29 duplicate check spike (SB2, 2026-12-18, read-only)

`POST /subscribers/current/servicerequest/duplicates/open` (and `/completed`) works as a Subscriber. `PageIndex` is 1-based: `PageIndex: 0` returns 500 "Unspecified error". Body that worked: `{LocationId, SetupId: 2752, AreaId: 3, ProblemType: "Heating/Air Conditioning", EquipmentType: "HVAC RTU", ProblemCode: "Coil Cleaning", TradeId: 120881, DaysOfHistoryToDisplay: 365, PageIndex: 1, PageSize: 10}`. It matches on the whole issue (area, problem type, equipment, code, trade): with only LocationId/TradeId it returns `[]`; with the full issue it returned WO 373106895 (HQ-NYC, SALES FLOOR, SydeTech, 1 day old, Normal) as an open duplicate. Rows are `WorkOrderViewModel` (TrackingNumber, Area, Age, Provider, Status, ...). `GET /odata/locations(id)/workorders/Service.GetDuplicates()` returned `[]`. The agent's own earlier creates of the same issue (three on one asset) were not refused, so the avoid path is the agent calling this before create and skipping when a row comes back.

### B-30 site audit spike (SB2, 2026-12-18, audit 2296091 at HQ-NYC)

- `GET /subscribers/current/locations/{loc}/siteaudit/templateTypes/{tpl}/auditInfo` returns the blank audit: `AuditorList.AuditAreas[].CheckLists[].CheckListItems[]` (each `{Name, Description, Status, StatusNumeric, Issues[], WorkOrderIds[], ...}`), plus `Areas`, `Templates`. Template 1504 (Standard Restaurant) timed out (500 after ~2 min); template 7822 "New One" returns in seconds (BOH area, 4 checklists, Bathroom 15 items).
- `POST` to the same path saves it. Body that worked (201 `{Saved: true, Sent: ""}`, no id returned): `{StartDate, FinishDate, Areas: [{Id, Name, SortOrder, WorkOrderIds: [], CheckLists: [{Name, Unlisted, SortOrder, WorkOrderIds: [], CheckListItems: [{Name, Description, Status, Date, Issues: [{Description, Date, Persistent, UserName, Attachments: []}]}]}]}], WorkOrderIds: [], Emails: "", SendEmails: false, Source}`. Find the new id in `GET .../siteaudit/audits/completed`; read it back with `GET .../siteaudit/completed/{id}`.
- Sent 3 items, first with `Status: 2` and one Issue. Read-back: `Score` 1 (`System` 1, `PassThreshold` 2, `Range` [1, 2]) and the Issue kept. `GET .../siteaudit/{id}/linkedWorkOrderIds` returned `[]`: saving an audit with a failed item and an Issue does **not** create a WO. WOs are linked only through `WorkOrderIds` (the auditor creating them separately), so B-30 needs the agent to create the WO itself, then post the audit with that WO id in `WorkOrderIds`. Not yet tried: audit post with a created WO id.

### B-68 warranty spike (SB2, 2026-12-18, asset 10948649, WO 373148462)

- `PUT /assets/{id}` is still not usable (B-80), so the warranty was set at create: `POST /assets` (Subscriber) with `Warranty: {Provider: {Type: "Fixed", Value: <providerId>, ProviderName}, Expiration: {Type: "FromInstallDate", Period: 12}}` returned 201 `{Id: 10948649}`. Read-back adds `WarrantyExpirationDate`/`ExpirationDate` (install 2026-12-01 + 12 months = 2027-12-01), `WarrantyProviderId`, `ProviderId`. Enum values come back as ints (Fixed 0, FromInstallDate 1). `Priority` and `Category` read back empty (not sent).
- A Subscriber `POST /workorders` with `AssetId` = that asset (ELECTRICAL, Rank 1 SydeTech) created WO 373148462, provider SydeTech, NTE 500, with warning "Failed to verify NTE". The WO's `Asset.Warranty` carries the whole warranty block.
- Not proven: whether the warranty provider overrides trade dispatch. The Fixed warranty provider here is the same as the Rank 1 provider, so routing looks identical either way. The test needs a second provider id as warranty provider.
- SB2 data left behind: asset 10948649 (tag HQNYC-PNL-WTY1) and WO 373148462 (OPEN; the agent's hourly pickup may plan it).
- **Repeat (2026-12-18, asset 10948650, WO 373148471):** asset with Fixed warranty provider Brad's Demo Co (2000056978) created 200; a Subscriber WO on it (no `ProviderId` in the create body) still went to **SydeTech** (Rank 1). So a Fixed warranty provider does not reroute a WO created through the API. If SC's UI rule exists, it is not applied on create here, or needs the warranty `Priority`/`Category` fields set, or the trade setting "warranty provider overrides". Extra SB2 data left: asset 10948650, WO 373148471.

### B-32 RFP spike (SB2, 2026-12-18, RFP 1102468)

- `POST /rfps` (Subscriber) works: body `{Number: "", Description, TradeId: 112195, DueHrs: 48, Status: "Open", Location: {Id: 2006964438}, ProviderId: 2000078685, Language: "en-US", ProposalNotificationEmail, ProviderEmail}` returned 201 `{id: 1102468}`. `GET /odata/rfps?$filter=Id eq 1102468` reads it back (Number `rfp1218262199`, DueDate = now + DueHrs, Status Open, Trade ELECTRICAL). The RFP carries the two email fields; SB2 may send notifications to them.
- The provider side is the gap: `GET /odata/rfps` as the SydeTech provider returns 401 error 504 "API call rejected by security permissions", and the `CreateProposal` model (`CheckProposalCreation`) has no RFP field. So a provider cannot see or answer an RFP through the API as far as found; the answer path is the emailed link or the UI. `PUT /rfps/{id}/assign` re-sends it to another provider; `DELETE /rfps/{id}` removes it.
- Not done: provider proposal against the RFP (no API route found), so no award. SB2 data left: RFP 1102468.
- RFP 1102468 deleted 2026-12-18 (`DELETE /rfps/1102468` 204; the OData read returns no row). `DELETE /rfps/{id}` works for the creating Subscriber.

## B-29 Guided Troubleshooting route (Swagger search, 2026-12-18)

`POST /workorders/solvedissue` ("Submit solved issue during troubleshooting") returns 201 with no body. Request model SubmitSolvedIssueModel: required LocationId (int) and Source (string); optional Type (Unknown, DuplicateWorkOrder, DecisionTree, DecisionTreeStop, IssueListMessage, IssueListCancelled), Category, Trade, Priority, CategoryId, TradeId, ProblemCode, ProblemDescription, WorkOrderId, NTE, CurrencyId. Errors: 400 code 503 (empty request), 401 code 504 (security permissions). Not yet called against SB2. No other troubleshooting route exists in the 666-path Swagger.

Live call (SB2, 2026-12-18): `POST /workorders/solvedissue` with Type DecisionTree, LocationId 2006964438, Source Web, Category MAINTENANCE, CategoryId 14350, Trade PLUMBING, Priority Normal, ProblemCode LEAKING, ProblemDescription "spike B-29 test" returned 201 with no body. The same body without CategoryId returns 400 code 2500 ("The specified condition was not met for 'Category Id'"). Category ids come from `GET /categories`. No read-back route found, so whether it shows in a dashboard count is unverified.

B-30 linked-WO test (SB2, 2026-12-18): created WO 373148560, then POSTed the audit (template 7822, HQ-NYC) with the id in `WorkOrderIds` at audit, area, checklist and item level, plus one Issue on the item. Response 201 `{Saved: true, Sent: ""}`. Audit id found via `GET /subscribers/current/siteaudit/audits/completed?locationId=...` (CompletedAudits, newest first; this route is not under the location path). `GET /subscribers/current/siteaudit/{auditId}/linkedWorkOrderIds` returned `[373148560]`; `GET /subscribers/current/siteaudit/completed/{auditId}` kept the id on the item. Note the read routes have no `/locations/{id}` prefix (earlier note that used it returned 404).

B-68 rule from Zac (2026-12-18): warranty routing only works while the warranty expiration date is in the future. Both SB2 test assets (10948649, 10948650) had expiry 2027-12-01, so the missed reroute is not an expiry problem. Seeded warranties must always expire in the future.

B-68 third test (SB2, 2026-12-18): `POST /assets` with `Warranty: {Priority: "EMERGENCY", PriorityId: 7993, Category: "MAINTENANCE", CategoryId: 14350, NTE: 750, Provider: {Type: "Fixed", Value: 2000056978, ProviderName: "Brad's Demo Co"}, Expiration: {Type: "FromInstallDate", Period: 12}}` returned 201 (asset 10948657) and read back with all fields. A Subscriber WO on it (373148565, Electrical) went to SydeTech with Priority Normal, Category REPAIR, NTE 500. The warranty provider, priority, category and NTE do not change a WO created through the API. Priority ids come from `GET /priorities`, category ids from `GET /categories`. Test data left on SB2: asset 10948657, WO 373148565.

### Release 0.32.0 notes (B-15, B-29)
- B-15: verified read-only on SB2 (2026-12-23, copy of the SB2 data dir): `GET /odata/locations({id})/workorders` with `$filter=Source eq 'PM' and (Status/Primary eq 'OPEN' or ...)`, `$select=Id,Trade,Source,Description,ScheduledDate` and `$expand=Provider($select=Id)` returns PM WOs at HQ-NYC held by our provider (2000078685). Those are old: ScheduledDate 2026-10-20. Description format on a real one: `... ANNUAL FIRE SUPPRESSION PPM - Service Window:1, Oct 2026 - 30, Oct 2026` (day, month year; not parsed). The pass plans from now, so overdue PM WOs get worked as soon as the toggle is on.
- B-15: `CanCreateInvoice` on the live WO is read by `invoice_submit` for PM plans. It was false after check-out on the two SB2 PM WOs; whether any PM WO allows an invoice is still unknown.
- B-29: the duplicate check uses `SetupId` = the Subscriber user's dashboard, `AreaId` = the agent's area, `DaysOfHistoryToDisplay` 30. `solvedissue` sends `Priority` and `Trade` as the issue list spells them (upper case); the spike used "Normal" and "PLUMBING". Both calls untested live in this release.

Verified live on SB2, 2026-12-23 (B-144): `POST /subscribers/current/servicerequest/duplicates/open` returned 200 and its first TrackingNumber matched the open WO for the same issue; `POST /workorders/solvedissue` returned 201 with the issue list's own Priority and Trade spelling and created no work order; the hourly PM list and re-read ran clean and six PM WOs were planned.
