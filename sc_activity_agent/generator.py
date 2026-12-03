"""Picks what WO to create: eligible trades (Rank 1 is ours), weighted issue choice, and the POST /workorders payload."""
import datetime as dt


def issues(issue_list):
    """Flatten the dashboard issue list (problems with no trade or no category name are skipped; a missing CategoryId is left out of the create and the server resolves it from the name, B-83; GET .../storedashboards/{id}/issuelist) to one dict per problem."""
    return [{"problem_type": pt["Name"], "item": it["Name"], "problem": p["Name"], "trade": p["Trade"],
             "trade_id": p["TradeId"], "priority": p["Priority"], "category": p["Category"]["Default"],
             "category_id": p.get("CategoryId") or None, "nte": float(p["Nte"] or 0), "attach_required": p.get("RequireAttachment") == "required"}
            for pt in issue_list["ProblemTypes"] for it in pt["Items"] for p in it["Problems"] if p["Trade"] and (p.get("Category") or {}).get("Default")]


def rank_one_trades(get, subscriber_id, provider_id, location_id):
    """Trades where this provider is Rank 1 at the location. get(path) -> parsed JSON (Subscriber token).
    1 + N calls (N = provider trades); cache the result and refresh on demand."""
    out = set()
    for t in get(f"/GetPrimaryRankedProviderTrades/{subscriber_id}/{provider_id}"):
        if location_id in get(f"/GetPrimaryRankedProviderLocations/{subscriber_id}/{provider_id}/{t['TradeId']}"):
            out.add(t["Trade"])
    return out


INCIDENT_ONLY = {("Windows/Glass Repairs", "Storefront glass replacement"), ("Exterior Door", "Door and frame replacement"),
                 ("General Repairs", "Water damage restoration")}   # (item, problem): large repairs that only make sense inside an incident (B-27)

# B-27 Scenario A: the trade a finding on a WO of this trade sends a follow-up to, first choice first
FOLLOWUP_TRADES = {"HVAC": ["ELECTRICAL"], "PLUMBING": ["GENERAL MAINTENANCE", "JANITORIAL"], "ELECTRICAL": ["GENERAL MAINTENANCE"],
                   "DOORS": ["GENERAL MAINTENANCE", "ELECTRICAL"], "GENERAL MAINTENANCE": ["ELECTRICAL", "PLUMBING"],
                   "KITCHEN EQUIPMENT": ["ELECTRICAL", "PLUMBING"], "REFRIGERATION": ["ELECTRICAL"], "FREIGHT EQUIPMENT": ["ELECTRICAL"],
                   "JANITORIAL": ["PLUMBING", "GENERAL MAINTENANCE"]}

# B-27 Scenario B: incident templates (docs/linked-wo-scenarios.md). The parent is General Repairs / Disaster Recovery; each row is (phase, item, problem),
# looked up in the dashboard's issue list, so trade, priority and NTE come from the list.
INCIDENT_PARENT = ("General Repairs", "Disaster Recovery")
INCIDENTS = {
    "storefront": {"damage": "a vehicle hit the storefront, breaking the glass, damaging the entry door and taking out the front lights", "rows": [
        ("make_safe", "Windows/Glass Repairs", "Board-up needed"), ("make_safe", "Windows/Glass Repairs", "Shattered glass"),
        ("make_safe", "Trash and Debris", "Trash removal"), ("repair", "Windows/Glass Repairs", "Storefront glass replacement"),
        ("repair", "Exterior Door", "Door and frame replacement"), ("repair", "Lighting", "All lights out"),
        ("finish", "General Repairs", "Exterior Painting Bid")]},
    "roof_leak": {"damage": "a roof leak flooded the sales floor, bringing down ceiling tiles and shorting the lights in that area", "rows": [
        ("make_safe", "Floors", "Spill cleanup"), ("make_safe", "Lighting", "All lights out"),
        ("repair", "General Repairs", "Ceiling Tile Repair and Replacement"), ("repair", "General Repairs", "Water damage restoration"),
        ("finish", "General Repairs", "Interior Painting Bid"), ("finish", "Carpet", "Carpet cleaning")]},
    "burst_pipe": {"damage": "a burst pipe flooded the back of the store, soaking the drywall and the carpet", "rows": [
        ("make_safe", "Pipes", "Burst pipe"), ("make_safe", "Floors", "Spill cleanup"),
        ("repair", "Drains", "Floor drain backing up"), ("repair", "General Repairs", "Water damage restoration"),
        ("finish", "General Repairs", "Sheetrock"), ("finish", "Carpet", "Carpet cleaning")]},
}


def find(all_issues, item, problem):
    """The issue with this equipment and problem name (spaces and case ignored, as the issue list has trailing spaces), or None."""
    key = (item.strip().lower(), problem.strip().lower())
    return next((i for i in all_issues if (i["item"].strip().lower(), i["problem"].strip().lower()) == key), None)


def eligible(all_issues, ours):
    """ours: set of trade names where Rank 1 at this location is one of our provider connections. Incident-only rows are left out."""
    return [i for i in all_issues if i["trade"] in ours and (i["item"].strip(), i["problem"].strip()) not in INCIDENT_ONLY]


def pick(rng, pool, mix=None):
    """mix: {trade: weight}. Trade is drawn by weight, then an issue uniformly within it. None if no pool."""
    trades = sorted({i["trade"] for i in pool})
    if not trades:
        return None
    trade = rng.choices(trades, [(mix or {}).get(t, 1) for t in trades])[0]
    return rng.choice([i for i in pool if i["trade"] == trade])


def payload(issue, loc, header_id, area_id, scheduled, now, test=False):
    """loc: {subscriber_id, id, store_id}. Status is deliberately omitted (SB2 rejects every value)."""
    f = "%Y-%m-%dT%H:%M:%S"
    body = {
        "ContractInfo": {"SubscriberId": loc["subscriber_id"], "LocationId": loc["id"], "StoreId": loc["store_id"],
                         "TradeName": issue["trade"], "TradeId": issue["trade_id"]},
        "Category": issue["category"], **({"CategoryId": issue["category_id"]} if issue["category_id"] else {}), "Priority": issue["priority"],
        "Nte": issue["nte"],
        "CallDate": now.strftime(f), "ScheduledDate": scheduled.strftime(f),
        "Description": f"{issue['problem']} - {issue['item']}", "ProblemCode": issue["problem"],
        "IssueRequestInfo": {"AreaId": area_id, "ProblemType": issue["problem_type"], "AssetType": issue["item"]},
        "DispatchSettingsInfo": {"IsTest": test, "NotificationDisabled": test},
        "ApiRequest": True, "IssueListHeaderId": header_id,
    }
    if issue.get("attach_required"):   # B-95: the issue list marks it RequireAttachment and a create without one is refused (916); the API lets us skip the check, so the photo follows the create
        body["IgnoreAttachmentsRequiredFlag"] = True
    return body


def daily_count(rng, per_month, day, days=(0, 1, 2, 3, 4)):
    """WOs to create on this date: only on an activity day, mean per_month spread over the activity days of a month (4.2 weeks), with Poisson-like variation."""
    if day.weekday() not in days:
        return 0
    mean = per_month / (4.2 * len(days))
    lam, n, p, L = mean, 0, 1.0, 2.718281828 ** -mean
    while True:
        p *= rng.random()
        if p <= L:
            return n
        n += 1
