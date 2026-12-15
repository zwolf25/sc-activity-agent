"""Derives a WO's current stage and today's action counts from saved plan steps."""
import datetime as dt
import json
from zoneinfo import ZoneInfo

STAGES = ["Declined", "Scheduled", "Proposal pending", "On site", "Awaiting return", "Awaiting review", "Unsatisfactory", "Invoice due",
          "Invoice pending", "Invoice rejected", "Payment due", "Closed"]


def stage(done):
    """done: list of (kind, payload dict) in plan order. Returns one of STAGES."""
    st = "Scheduled"
    for kind, p in done:
        if kind == "proposal_create":
            st = "Proposal pending"
        elif kind == "proposal_decide":
            st = "Scheduled"
        elif kind == "decline":
            st = "Declined"
        elif kind in ("reassign", "accept"):
            st = "Scheduled"   # 0.22.4: a declined WO is back on the plan once it is reassigned and accepted
        elif kind == "check_in":
            st = "On site"
        elif kind == "check_out":
            st = "Awaiting review" if p.get("final") else "Awaiting return"
        elif kind == "review":
            st = "Unsatisfactory" if p.get("unsatisfactory") else "Invoice due"   # B-25: a low rating sends the provider back
        elif kind == "invoice_submit":
            st = "Invoice pending"
        elif kind == "invoice_decide":
            st = "Payment due" if p.get("approve") else "Invoice rejected"
        elif kind == "invoice_pay":
            st = "Closed"
    return st


def by_stage(db):
    counts = dict.fromkeys(STAGES, 0)
    for w in db.execute("SELECT id FROM work_orders WHERE state='active'"):
        rows = db.execute("SELECT kind,payload FROM steps WHERE wo_id=? AND state='done' ORDER BY seq", (w["id"],)).fetchall()
        counts[stage([(r["kind"], json.loads(r["payload"])) for r in rows])] += 1
    return counts


def link_text(ctx):
    """B-125: how a WO is linked to others, from its saved ctx ('' when it is not): a child names its parent and part number, a parent its children."""
    if ctx.get("parent"):
        return f"part {ctx['part']} of {ctx['parts']} of the incident on WO {ctx['parent']}" if ctx.get("part") else f"follow-up to WO {ctx['parent']}"
    kids = [k["wo"] for k in ctx.get("children", []) if k.get("wo")]
    if kids:
        return f"incident with {len(kids)} linked WOs: {', '.join(map(str, kids))}"
    if (ctx.get("found") or {}).get("child"):
        return f"follow-up WO {ctx['found']['child']}"
    return ""


def in_stage(db, name):
    """B-64: the active WOs in one stage, each with its next pending step (kind and due time, None when nothing is pending), soonest first."""
    out = []
    for w in db.execute("SELECT * FROM work_orders WHERE state='active'"):
        rows = db.execute("SELECT kind,payload FROM steps WHERE wo_id=? AND state='done' ORDER BY seq", (w["id"],)).fetchall()
        if stage([(r["kind"], json.loads(r["payload"])) for r in rows]) == name:
            nxt = db.execute("SELECT kind,due_at FROM steps WHERE wo_id=? AND state='pending' ORDER BY seq LIMIT 1", (w["id"],)).fetchone()
            out.append(dict(w, next_kind=nxt["kind"] if nxt else None, next_due=nxt["due_at"] if nxt else None))
    return sorted(out, key=lambda r: (r["next_due"] is None, r["next_due"] or 0))


NOTE = {"ack": "acknowledge", "eta": "ETA update", "onsite": "on site", "return": "return visit", "parts": "parts needed",
        "access": "access", "followup": "follow-up", "created": "WO created", "reschedule": "reschedule", "noshow": "no-show",
        "assess": "incident damage assessment"}


def detail(kind, p):
    """One-line context for a step, from its saved payload. Empty when there is nothing useful to add."""
    if kind in ("prov_note", "sub_note"):
        return "Note: " + NOTE.get(p.get("situation"), p.get("situation", ""))
    if kind in ("proposal_decide", "invoice_decide"):
        return "Will approve" if p.get("approve") else "Will reject"
    if kind == "check_in":
        late = {True: ", late", False: ", on time"}.get(p.get("late"), "")
        return f"Visit {p.get('visit', 1)}{late}"
    if kind == "check_out":
        return f"Visit {p.get('visit', 1)}, " + ("work complete" if p.get("final") else "parts on order, return visit")
    if kind == "invoice_pay":
        return "Marks the invoice paid"
    if kind == "decline":
        return "Provider declines"
    if kind == "reassign":
        return "Moves the WO to another provider, or cancels if none can take it"
    if kind == "reschedule":
        return "Moves the scheduled date later"
    if kind == "cancel":
        return "Cancels after a decline or no-show"
    if kind == "invoice_submit":
        return "Resubmission after reject" if p.get("situation") == "invoice_fix" else ""
    if kind == "found":
        return "Provider notes work for another trade found on the visit"
    if kind == "followup":
        return "Creates a linked follow-up WO for that finding"
    if kind == "incident":
        return "Creates the incident's linked WOs, scheduled by phase"
    return ""


def week_start(tz="America/New_York", now=None):
    """Monday 00:00 of the local calendar week."""
    z = ZoneInfo(tz)
    d = dt.datetime.fromtimestamp(now, z) if now else dt.datetime.now(z)
    return (d - dt.timedelta(days=d.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)


# the week table: planned steps, plus the creations the agent has timed but not made yet (the creator's `create_slots` setting)
PLANNED = ("(SELECT s.id, s.kind, s.state, s.due_at, s.payload, w.sc_id, w.location FROM steps s JOIN work_orders w ON w.id=s.wo_id "
           "UNION ALL SELECT 0, 'create_wo', 'pending', json_extract(j.value, '$.at'), '{}', NULL, json_extract(j.value, '$.loc') "
           "FROM settings c, json_each(c.value, '$.due') j WHERE c.key='create_slots' "
           "AND json_extract(j.value, '$.loc') IN (SELECT store_id FROM locations WHERE enabled=1)) s")


def week(db, tz="America/New_York", now=None, hide_done=False, hide_skipped=True, page=1, size=10, weeks_ahead=0):
    """Steps and pending WO creations planned for the local calendar week (Monday to Sunday), `weeks_ahead` weeks from now, oldest first; skipped steps (their WO was cancelled or ended) can be hidden: (rows, total, pages, page)."""
    mon = week_start(tz, now) + dt.timedelta(days=7 * weeks_ahead)
    lo, hi = mon.timestamp(), (mon + dt.timedelta(days=7)).timestamp()
    where = "s.due_at>=? AND s.due_at<?" + (" AND s.state!='skipped'" if hide_skipped else "") + (" AND s.state!='done'" if hide_done else "")
    total = db.execute(f"SELECT COUNT(*) FROM {PLANNED} WHERE {where}", (lo, hi)).fetchone()[0]
    pages = max(1, -(-total // size))
    page = min(max(1, page), pages)
    rows = db.execute(f"SELECT s.kind, s.state, s.due_at, s.payload, s.sc_id, s.location FROM {PLANNED} WHERE {where} ORDER BY s.due_at, s.id LIMIT ? OFFSET ?", (lo, hi, size, (page - 1) * size)).fetchall()
    return rows, total, pages, page
