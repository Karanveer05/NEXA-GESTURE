"""
world_clock — the time anywhere, and time-zone conversion. Works offline.

    "what time is it in Tokyo"            → current time there, and how far ahead/behind you it is
    "when it is 3 pm in London, what time is it in Delhi" → at="3pm", from_place="London", place="Delhi"

Understands cities ("new york", "bengaluru"), abbreviations (IST, PST, GMT …) and any IANA zone name
("Asia/Tokyo"). Daylight-saving time is handled by the system's time-zone database.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

_CITIES = {
    # North America
    "new york": "America/New_York", "nyc": "America/New_York", "washington": "America/New_York",
    "boston": "America/New_York", "miami": "America/New_York", "atlanta": "America/New_York",
    "chicago": "America/Chicago", "houston": "America/Chicago", "dallas": "America/Chicago",
    "denver": "America/Denver", "phoenix": "America/Phoenix", "los angeles": "America/Los_Angeles",
    "la": "America/Los_Angeles", "san francisco": "America/Los_Angeles", "seattle": "America/Los_Angeles",
    "las vegas": "America/Los_Angeles", "anchorage": "America/Anchorage", "honolulu": "Pacific/Honolulu",
    "toronto": "America/Toronto", "vancouver": "America/Vancouver", "montreal": "America/Toronto",
    "mexico city": "America/Mexico_City", "california": "America/Los_Angeles", "texas": "America/Chicago",
    "florida": "America/New_York", "silicon valley": "America/Los_Angeles", "new york city": "America/New_York",
    "east coast": "America/New_York", "west coast": "America/Los_Angeles", "pacific": "America/Los_Angeles",
    "eastern": "America/New_York", "central": "America/Chicago", "mountain": "America/Denver",
    "ontario": "America/Toronto", "british columbia": "America/Vancouver", "washington dc": "America/New_York",
    # South America
    "sao paulo": "America/Sao_Paulo", "rio": "America/Sao_Paulo", "buenos aires": "America/Argentina/Buenos_Aires",
    "bogota": "America/Bogota", "lima": "America/Lima", "santiago": "America/Santiago",
    # Europe
    "london": "Europe/London", "uk": "Europe/London", "dublin": "Europe/Dublin", "lisbon": "Europe/Lisbon",
    "madrid": "Europe/Madrid", "paris": "Europe/Paris", "berlin": "Europe/Berlin", "rome": "Europe/Rome",
    "amsterdam": "Europe/Amsterdam", "brussels": "Europe/Brussels", "zurich": "Europe/Zurich",
    "vienna": "Europe/Vienna", "stockholm": "Europe/Stockholm", "oslo": "Europe/Oslo",
    "copenhagen": "Europe/Copenhagen", "helsinki": "Europe/Helsinki", "warsaw": "Europe/Warsaw",
    "prague": "Europe/Prague", "athens": "Europe/Athens", "istanbul": "Europe/Istanbul",
    "moscow": "Europe/Moscow", "kyiv": "Europe/Kyiv", "kiev": "Europe/Kyiv",
    # Africa / Middle East
    "cairo": "Africa/Cairo", "nairobi": "Africa/Nairobi", "lagos": "Africa/Lagos",
    "johannesburg": "Africa/Johannesburg", "cape town": "Africa/Johannesburg", "casablanca": "Africa/Casablanca",
    "dubai": "Asia/Dubai", "abu dhabi": "Asia/Dubai", "uae": "Asia/Dubai", "riyadh": "Asia/Riyadh",
    "doha": "Asia/Qatar", "kuwait": "Asia/Kuwait", "tehran": "Asia/Tehran", "tel aviv": "Asia/Jerusalem",
    "jerusalem": "Asia/Jerusalem",
    # South / Central Asia
    "india": "Asia/Kolkata", "delhi": "Asia/Kolkata", "new delhi": "Asia/Kolkata", "mumbai": "Asia/Kolkata",
    "bombay": "Asia/Kolkata", "kolkata": "Asia/Kolkata", "calcutta": "Asia/Kolkata", "chennai": "Asia/Kolkata",
    "bangalore": "Asia/Kolkata", "bengaluru": "Asia/Kolkata", "hyderabad": "Asia/Kolkata", "pune": "Asia/Kolkata",
    "jaipur": "Asia/Kolkata", "ahmedabad": "Asia/Kolkata", "chandigarh": "Asia/Kolkata", "lucknow": "Asia/Kolkata",
    "amritsar": "Asia/Kolkata", "ludhiana": "Asia/Kolkata", "patiala": "Asia/Kolkata", "punjab": "Asia/Kolkata",
    "karachi": "Asia/Karachi", "lahore": "Asia/Karachi", "islamabad": "Asia/Karachi", "pakistan": "Asia/Karachi",
    "dhaka": "Asia/Dhaka", "kathmandu": "Asia/Kathmandu", "colombo": "Asia/Colombo",
    "tashkent": "Asia/Tashkent", "kabul": "Asia/Kabul",
    # East / South-East Asia, Pacific
    "bangkok": "Asia/Bangkok", "jakarta": "Asia/Jakarta", "singapore": "Asia/Singapore",
    "kuala lumpur": "Asia/Kuala_Lumpur", "manila": "Asia/Manila", "hanoi": "Asia/Ho_Chi_Minh",
    "ho chi minh": "Asia/Ho_Chi_Minh", "hong kong": "Asia/Hong_Kong", "shanghai": "Asia/Shanghai",
    "beijing": "Asia/Shanghai", "china": "Asia/Shanghai", "taipei": "Asia/Taipei", "seoul": "Asia/Seoul",
    "tokyo": "Asia/Tokyo", "japan": "Asia/Tokyo", "osaka": "Asia/Tokyo",
    "sydney": "Australia/Sydney", "melbourne": "Australia/Melbourne", "brisbane": "Australia/Brisbane",
    "perth": "Australia/Perth", "adelaide": "Australia/Adelaide", "auckland": "Pacific/Auckland",
    "wellington": "Pacific/Auckland",
}
_ABBR = {
    "ist": "Asia/Kolkata", "utc": "UTC", "gmt": "Europe/London", "est": "America/New_York",
    "edt": "America/New_York", "cst": "America/Chicago", "cdt": "America/Chicago", "mst": "America/Denver",
    "mdt": "America/Denver", "pst": "America/Los_Angeles", "pdt": "America/Los_Angeles",
    "bst": "Europe/London", "cet": "Europe/Paris", "cest": "Europe/Paris", "eet": "Europe/Athens",
    "msk": "Europe/Moscow", "jst": "Asia/Tokyo", "kst": "Asia/Seoul", "sgt": "Asia/Singapore",
    "hkt": "Asia/Hong_Kong", "pkt": "Asia/Karachi", "gst": "Asia/Dubai", "aest": "Australia/Sydney",
    "aedt": "Australia/Sydney", "nzst": "Pacific/Auckland", "nzdt": "Pacific/Auckland",
}

_ALL_ZONES: dict[str, str] | None = None


def _now() -> datetime:
    """Seam for tests."""
    return datetime.now(timezone.utc)


def _local_tz():
    return datetime.now().astimezone().tzinfo


def resolve_zone(place: str):
    """(tzinfo, label) for a city / abbreviation / IANA name, or (None, None)."""
    global _ALL_ZONES
    key = re.sub(r"^(?:the\s+)?(?:time\s+)?(?:in\s+)?", "", re.sub(r"[^a-z/_ ]", " ", (place or "").lower())).strip()
    key = re.sub(r"\s+", " ", key)
    if not key:
        return None, None
    if key in ("here", "local", "my time", "me", "my place", "home"):
        return _local_tz(), "your local time"
    iana = _CITIES.get(key) or _ABBR.get(key)
    if iana:
        label = key.upper() if key in _ABBR else key.title()
        return ZoneInfo(iana), label
    if _ALL_ZONES is None:
        _ALL_ZONES = {z.lower(): z for z in available_timezones()}
        _ALL_ZONES.update({z.split("/")[-1].lower().replace("_", " "): z for z in available_timezones() if "/" in z})
    z = _ALL_ZONES.get(key) or _ALL_ZONES.get(key.replace(" ", "_"))
    return (ZoneInfo(z), z.split("/")[-1].replace("_", " ")) if z else (None, None)


def parse_clock(text: str):
    """(hour, minute) from '3pm', '3:30 pm', '15:30', 'noon', 'midnight'; None if unclear."""
    t = (text or "").lower().strip()
    if t in ("noon", "midday"):
        return 12, 0
    if t == "midnight":
        return 0, 0
    m = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", t)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
    if mi > 59 or h > 23 or (ap and not 1 <= h <= 12):
        return None
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    return h, mi


def _fmt(dt: datetime) -> str:
    return f"{dt.strftime('%I:%M %p').lstrip('0')} on {dt.strftime('%A')}, {dt.day} {dt.strftime('%B')}"


def _offset_text(delta: timedelta, who: str) -> str:
    minutes = int(round(delta.total_seconds() / 60))
    if minutes == 0:
        return f"the same time as {who}"
    h, m = divmod(abs(minutes), 60)
    span = (f"{h} h" if h else "") + (f" {m} min" if m else "")
    return f"{span.strip()} {'ahead of' if minutes > 0 else 'behind'} {who}"


def _zone_name(dt: datetime) -> str:
    return dt.tzname() or ""


def world_clock(parameters: dict = None, player=None, **_) -> str:
    p = parameters or {}
    place = str(p.get("place") or "").strip()
    if not place:
        return "Which city or time zone?"
    tz, label = resolve_zone(place)
    if tz is None:
        return (f"I don't know the time zone for “{place}”. Try a big city nearby, an abbreviation like IST or "
                "PST, or a name like Asia/Tokyo.")
    now = _now()
    at = str(p.get("at") or "").strip()
    if not at:
        there = now.astimezone(tz)
        here = now.astimezone(_local_tz())
        diff = there.utcoffset() - here.utcoffset()
        return (f"In {label} it is {_fmt(there)} ({_zone_name(there)}), "
                f"{_offset_text(diff, 'you')}.")
    clock = parse_clock(at)
    if clock is None:
        return f"I couldn't read “{at}” as a time. Say something like 3pm, 15:30 or noon."
    src_name = str(p.get("from_place") or "").strip()
    src_tz, src_label = resolve_zone(src_name) if src_name else (_local_tz(), "your local time")
    if src_tz is None:
        return f"I don't know the time zone for “{src_name}”."
    base = now.astimezone(src_tz).replace(hour=clock[0], minute=clock[1], second=0, microsecond=0)
    target = base.astimezone(tz)
    day_note = ""
    if target.date() > base.date():
        day_note = " the next day"
    elif target.date() < base.date():
        day_note = " the previous day"
    return (f"{base.strftime('%I:%M %p').lstrip('0')} {_zone_name(base)} ({src_label}) is "
            f"{target.strftime('%I:%M %p').lstrip('0')} {_zone_name(target)} in {label}{day_note}.")


TOOL = {
    "name": "world_clock",
    "description": (
        "The time in any city or time zone, and time-zone conversion. Use for 'what time is it in Tokyo', "
        "'time in New York', 'is it morning in London', 'when it's 3 pm in India what time is it in "
        "California' (at='3pm', from_place='India', place='California'). Works offline. For the user's own "
        "local time just answer directly."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "place": {"type": "STRING", "description": "City, abbreviation (IST, PST) or zone name to show/convert TO"},
            "at": {"type": "STRING", "description": "Optional clock time to convert, e.g. '3pm', '15:30', 'noon'"},
            "from_place": {"type": "STRING", "description": "Where `at` is measured (default: the user's local time)"},
        },
        "required": ["place"],
    },
    "handler": world_clock,
}
