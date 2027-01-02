"""The one way the app writes a date and time: "Fri Jan 02, 9:04 pm" (12-hour clock, no leading zero on the hour).
Built by hand because strftime has no hour code without a leading zero that Windows also accepts."""
import difflib
import re


def clock(h, m=0):
    """8, 5 -> "8:05 am"; 0 -> "12:00 am"."""
    return f"{h % 12 or 12}:{m:02d} {'am' if h % 24 < 12 else 'pm'}"


def clock_text(hhmm):
    """"20:00" (a 24-hour time field's value) -> "8:00 pm"; anything else comes back unchanged."""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(hhmm or ""))
    return clock(int(m[1]), int(m[2])) if m else hhmm


def stamp_dt(d):
    """A datetime as "Fri Jan 02, 9:04 pm"."""
    return f"{d:%a %b %d}, {clock(d.hour, d.minute)}"


def fuzzy(query, *fields):
    """True when every word of `query` is in the fields, as a substring or as a near miss of a word (typo tolerant)."""
    hay = " ".join(str(f) for f in fields if f is not None).lower()
    words = None
    for t in re.findall(r"\w+", query.lower()):
        if t in hay:
            continue
        words = words or set(re.findall(r"\w+", hay))
        if len(t) < 4 or not any(difflib.SequenceMatcher(None, t, w).ratio() >= 0.75 for w in words):
            return False
    return True
