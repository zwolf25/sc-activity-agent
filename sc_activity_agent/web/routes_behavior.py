"""Behavior page: the sliders and their save route (B-133, split out of app.py)."""
import time

from fastapi import Request
from fastapi.responses import RedirectResponse

from .. import creator, planner

# key, label, hint, min, max, step
# Order = where the behavior first shows up in the WO flow, earliest first (create, accept, proposal, visits, review, invoice, payment), global settings last.
# A new slider goes in at its place in that flow, not at the end.
SLIDERS = [("wo_per_month", "Work orders per month", "Per enabled location, spread over the activity days. Linked follow-up and incident WOs count toward it", 0, 600, 5),
           ("solved_issue", "Solved by troubleshooting %", "Share of new work orders that never get created: the issue is recorded as solved by Guided Troubleshooting. ServiceChannel has no way to read this back, so check it in the Audit log (action solved_issue). Counts toward the monthly volume", 0, 100, 1),
           ("photo_before", "Before photo on new WOs %", "Share of new work orders created with a photo of the problem, from the library for the trade", 0, 100, 1),
           ("asset_on_create", "WOs created with an asset %", "Share of new work orders created with a seeded asset on them, when the location has one for the issue's equipment (HVAC RTU, Generator, Electrical Panel, Exit Signs, Lighting, Water Heater, Backflow Preventer, Flushometer Valve)", 0, 100, 1),
           ("followup_incident", "Incident WOs with linked work orders %", "Share of new work orders that are an incident (a vehicle hits the storefront, a roof leak, a burst pipe): a Disaster Recovery WO whose provider assesses the damage the same day, then the Subscriber creates 5 to 7 linked WOs in the trades needed, scheduled as make safe, repair and finish. One open incident per location; each adds 5 to 7 WOs", 0, 100, 1),
           ("repeat_issue", "Repeat issues %", "Share of new work orders that repeat the issue of a finished work order 30 to 90 days old at the same location (same trade, equipment and problem). A repeat reuses the earlier WO's asset when it had one, even when 'WOs created with an asset' is 0. At most 3 per issue", 0, 100, 1),
           ("recall", "Recalls %", "Share of new work orders that are a recall of a finished work order 30 days or less old (same location, trade, equipment and problem): created with RecallWorkOrder set to the earlier WO. ServiceChannel accepts the link but we have not seen it shown, so it is unverified. Same asset as the earlier WO when it had one", 0, 100, 1),
           ("emergency_hours", "Treat as emergency up to (hours)", "A WO whose original ETA is at most this many hours after its call date gets the fast emergency plan; 0 = never", 0, 72, 1),
           ("sub_notes", "Subscriber notes per WO", "Average", 0, 8, 0.5),
           ("prov_notes", "Provider notes per WO", "Average", 0, 8, 0.5),
           ("decline", "Provider declines %", "The provider declines instead of accepting; the WO is cancelled 1 to 3 days later. Turn off auto-reassign for the trade (SC admin) or the WO moves to another provider", 0, 100, 1),
           ("reassign", "Reassign after a decline %", "Of the declines, the share the Subscriber moves to another provider with a contract for the trade at the location; the rest, and any with no such provider, are cancelled", 0, 100, 1),
           ("no_show", "Provider no-shows %", "The provider accepts but never arrives. The Subscriber notes it and moves the WO to another provider with a contract for the trade, or cancels it if none can take it", 0, 100, 1),
           ("reschedule", "Reschedules %", "The provider moves the scheduled date 1 to 3 business days later than the original date", 0, 100, 1),
           ("proposal_rate", "Proposal rate %", "Share of WOs that get a proposal", 0, 100, 1),
           ("proposal_approval", "Proposal approval %", "Rest are rejected", 0, 100, 1),
           ("proposal_review_days", "Average days to approve or reject a proposal", "Activity days from submission to the Subscriber's decision (any one takes 1 to twice this, minus 1)", 1, 60, 1),
           ("proposal_hold", "Proposals put on hold %", "Share of proposals the Subscriber puts On Hold with a comment at first review instead of deciding. The decision follows after the hold wait below", 0, 100, 1),
           ("proposal_hold_days", "Average days to decide a proposal after it was put on hold", "Activity days the Subscriber's decision waits after the proposal is put On Hold, by the agent or by a person in ServiceChannel (any one takes 1 to twice this, minus 1)", 1, 60, 1),
           ("late_checkin", "Late check-in %", "Provider arrives after the scheduled date", 0, 100, 1),
           ("asset_on_site", "Provider attaches an asset on site %", "Of the work orders created without an asset, the share where the provider attaches one between check-in and check-out: the asset for the issue's equipment, or any seeded asset in the WO's trade at the location", 0, 100, 1),
           ("late_days", "Average days late", "", 1, 7, 1),
           ("first_time_fix", "First-time fix %", "Rest need 2 or 3 visits", 0, 100, 1),
           ("time_on_site_hrs", "Average time on site (hours)", "Check-in to check-out per visit", 0.5, 8, 0.5),
           ("multi_tech", "Two-technician visits %", "Share of visits worked by 2 technicians (needs 2 check-in techs on the provider)", 0, 100, 1),
           ("rt_asset", "Refrigerant asset on HVAC and Refrigeration WOs %", "Share of the HVAC and Refrigeration work orders without an asset that get one of the agent's refrigerant assets at the location just before the final check-out. None is attached when the location has none for the trade (today only HVAC rooftop units are refrigerant assets)", 0, 100, 1),
           ("photo_after", "After photo on closing note %", "Share of finished work orders where the provider posts a work-complete note with a photo of the finished work, from the same scene as the before photo", 0, 100, 1),
           ("followup_found", "Follow-up WOs found on the visit %", "Share of finished work orders where the provider's closing note reports a problem for another trade (an HVAC tech finds an electrical fault), and the Subscriber creates a linked follow-up WO for it the same day or the next activity day", 0, 100, 1),
           ("star_rating", "Star rating on review %", "Share of reviews that carry a star rating. The rest are a plain confirm with a note. Unsatisfactory work % below splits the rated ones", 0, 100, 1),
           ("rework", "Unsatisfactory work % of rated reviews", "Share of rated reviews that get 1 or 2 stars and a comment (the rest get 3 to 5). The WO is marked Unsatisfactory; the WO goes back to In Progress, the provider returns onsite to finish, and the Subscriber reviews again", 0, 100, 1),
           ("rework_again", "Second rework round %", "Of the second reviews after a return visit, the share rated unsatisfactory again: the provider returns a second time. A third review is always satisfactory", 0, 100, 1),
           ("rework_proposal", "Rework visits that start with a proposal %", "Share of return visits where the provider first sends a proposal for the extra work. The Subscriber approves it, then the provider returns. Needs a proposal approver; verify on SB2 first", 0, 100, 1),
           ("invoice_rate_flaw", "Invoices with a wrong rate %", "The provider bills labor above the agreed rate. The Subscriber sees the rate flag, rejects, and the provider resubmits at the agreed rate", 0, 100, 1),
           ("invoice_hours_flaw", "Invoices billing extra hours %", "The provider bills more labor hours than the time on site. The Subscriber rejects, and the provider resubmits with the hours on site", 0, 100, 1),
           ("invoice_approval", "Invoice approval %", "Rest are rejected and resubmitted", 0, 100, 1),
           ("invoice_review_days", "Average days to approve or reject an invoice", "Activity days from submission to the Subscriber's decision (any one takes 1 to twice this, minus 1)", 1, 60, 1),
           ("invoice_hold", "Invoices put on hold %", "Share of invoices the Subscriber puts On Hold with a comment at first review instead of deciding. The approval or rejection follows after the hold wait below", 0, 100, 1),
           ("invoice_hold_days", "Average days to decide an invoice after it was put on hold", "Activity days the Subscriber's decision waits after the invoice is put On Hold, by the agent or by a person in ServiceChannel (any one takes 1 to twice this, minus 1)", 1, 60, 1),
           ("pay_days", "Average days to pay", "After the invoice is approved (30 = Net 30 terms)", 1, 90, 1),
           ("hours_start", "Activity starts (hour)", "Local time at the location", 0, 23, 1),
           ("hours_end", "Activity ends (hour)", "", 1, 24, 1)]


def register(app, store, page):
    @app.get("/behavior")
    def behavior(request: Request):
        cur = {**planner.DEFAULTS, **store.get("behavior", {})}
        return page(request, "behavior", sliders=SLIDERS, cur=cur, dup_on=store.get("dup_check", True))

    @app.post("/behavior")
    async def save_behavior(request: Request):
        form = await request.form()
        vals = {k: float(form[k]) for k, *_ in SLIDERS if k in form}
        if "hours_start" in vals and "hours_end" in vals:
            vals["hours_end"] = max(vals["hours_end"], vals["hours_start"] + 1)
        days = sorted({int(d) for d in form.getlist("days") if d in list("0123456")}) or [0, 1, 2, 3, 4]   # at least one day, or nothing would ever run
        old = {**planner.DEFAULTS, **store.get("behavior", {})}
        store.put("behavior", {**vals, "days": days})
        if any(old.get(k) != ({**vals, "days": days}).get(k, old.get(k)) for k in ("wo_per_month", "days", "hours_start", "hours_end")):
            creator.reroll_future(store, time.time())   # the creation times already rolled for the coming days used the old values
        store.put("days", days)
        if "dup_on" in form:   # B-148: the duplicate check sits in the creation flow, after Work orders per month
            store.put("dup_check", form["dup_on"] == "on")
        for k in ("hours_start", "hours_end"):
            if k in vals:
                store.put(k, int(vals[k]))
        return RedirectResponse("/behavior", 303)
