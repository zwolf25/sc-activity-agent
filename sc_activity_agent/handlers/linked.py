"""B-27 linked work orders (docs/linked-wo-scenarios.md). Scenario A: after the final check-out the provider notes a finding for another trade
(`found`), then the Subscriber creates a child WO for it and notes the parent (`followup`). Scenario B: after an incident parent's damage
assessment the Subscriber creates every child WO of the incident at once, each scheduled by phase, and lists them on the parent (`incident`).

A child is created at most once: its id (or the failure) is saved in the parent's ctx before anything else, so a retried step never
creates it again. A failed create is not retried (it leaves a VOID shell); it is logged like any other failed create and the rest go ahead."""
import time

from .. import content, generator, planner
from ..client import ScError

PHASE = {"make_safe": "make safe", "repair": "repair", "finish": "finish"}


def trade_text(t):
    t = t.strip()
    return t if len(t) <= 4 else t.lower()   # "HVAC" stays, "GENERAL MAINTENANCE" reads as "general maintenance"


def build(rt, call, ctx_of):
    def creator(wo):
        from ..creator import Creator   # creator imports the engine, which imports the handlers
        loc = rt.location(wo["location"])
        return loc, Creator(rt.store, rt, rt.rng).pin(loc)

    def note(wo, step, role, situation, ctx):
        call(wo, step, "POST", f"/workorders/{wo['sc_id']}/notes",
             body={"Note": content.note(role, situation, ctx, rt.rng), "NotifyFollowers": False, "DoNotSendEmail": True})

    def create(cr, loc, *a, **kw):
        """The new child's id, or None when ServiceChannel refused the create (logged, not retried). A pause raises: nothing was sent."""
        try:
            return cr.create_linked(loc, *a, **kw)
        except ScError as e:
            if e.status == 0:
                raise
            cr.failed(loc, e)
            return None

    def found(engine, wo, step):
        c = ctx_of(wo)
        f = c.get("found")
        if not f:
            loc, cr = creator(wo)
            i = cr.followup_issue(loc, wo["trade"] or "")
            if not i:
                return   # nothing in a paired trade is ours here: no finding, and the followup step does nothing
            f = {"pick": i, "finding": f"a problem with the {i['item'].strip().lower()} ({i['problem'].strip().lower()})", "child_trade": trade_text(i["trade"])}
            rt.save_ctx(wo, found=f)
        note(wo, step, "provider", "found", {**c, "finding": f["finding"], "child_trade": f["child_trade"]})

    def followup(engine, wo, step):
        c = ctx_of(wo)
        f = c.get("found")
        if not f:
            return
        if "child" not in f:
            loc, cr = creator(wo)
            i = f["pick"]
            desc = f"Found on WO {wo['sc_id']}: {f['finding']}. {i['problem'].strip()} - {i['item'].strip()}"
            f = {**f, "child": create(cr, loc, i, wo["sc_id"], desc, ctx={"finding": f["finding"]}, asset=c.get("asset_id"))}
            rt.save_ctx(wo, found=f)
        if f["child"]:
            note(wo, step, "subscriber", "followup_created", {**c, "child": f["child"], "finding": f["finding"], "child_trade": f["child_trade"]})

    def incident(engine, wo, step):
        c = ctx_of(wo)
        if c.get("incident") not in generator.INCIDENTS:
            return
        loc, cr = creator(wo)
        rows = c.get("incident_rows")
        if rows is None:
            rows = [[phase, i] for phase, i in cr.incident_rows(loc, c["incident"])]
            rt.save_ctx(wo, incident_rows=rows)
        kids = list(c.get("children", []))
        cfg, tz = rt.store.get("behavior", {}), loc["tz"] or "America/New_York"
        for n, (phase, i) in enumerate(rows, 1):
            if n <= len(kids):
                continue   # made (or refused) on an earlier try of this step
            desc = f"Part {n} of {len(rows)} of the incident on WO {wo['sc_id']}: {c['damage']}. {i['problem'].strip()} - {i['item'].strip()}"
            kid = create(cr, loc, i, wo["sc_id"], desc, start=planner.phase_start(rt.rng, time.time(), phase, cfg, tz), ctx={"part": n, "parts": len(rows)})
            kids.append({"wo": kid, "trade": i["trade"], "phase": phase})
            rt.save_ctx(wo, children=kids)
        made = [k for k in kids if k["wo"]]
        if made:
            listing = "; ".join(f"WO {k['wo']} ({trade_text(k['trade'])}, {PHASE[k['phase']]})" for k in made)
            note(wo, step, "subscriber", "incident_created", {**c, "children": listing})

    return {"found": found, "followup": followup, "incident": incident}
