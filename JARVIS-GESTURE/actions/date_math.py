"""
date_math — calendar arithmetic that language models get wrong. Works offline.

    days_until  "how many days until 15 August"        days_since  "how long since 1 January 2000"
    weekday     "what day of the week is 26 January 2027"
    add         "what is the date 45 days from now" / "3 months after 10 March"
    diff        "how many days between 12 March and 30 June"
    age         "how old is someone born on 4 July 1999"

Dates may be written "15 Aug 2026", "2026-08-15", "15/08/2026" (day first), or said as "today",
"tomorrow", "next friday", "in 3 weeks". A date with no year means its next occurrence.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from dateutil import parser as _dp
from dateutil.relativedelta import relativedelta

_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _today() -> date:
    """Seam for tests."""
    return date.today()


def parse_date(text: str, today: date | None = None, past_ok: bool = False) -> date | None:
    """A date from words or digits, or None. A missing year means the next occurrence (unless past_ok)."""
    today = today or _today()
    t = re.sub(r"\s+", " ", (text or "").lower().replace(",", " ")).strip()
    t = re.sub(r"\b(\d{1,2})(st|nd|rd|th)\b", r"\1", t)
    t = re.sub(r"^(?:on|the)\s+", "", t)
    if not t:
        return None
    if t == "today":
        return today
    if t == "tomorrow":
        return today + timedelta(days=1)
    if t == "yesterday":
        return today - timedelta(days=1)
    m = re.fullmatch(r"(next|last|this)\s+(" + "|".join(_WEEKDAYS) + ")", t)
    if m:
        target = _WEEKDAYS.index(m.group(2))
        delta = (target - today.weekday()) % 7
        if m.group(1) == "next":
            return today + timedelta(days=delta or 7)
        if m.group(1) == "last":
            return today - timedelta(days=(today.weekday() - target) % 7 or 7)
        return today + timedelta(days=delta)
    m = re.fullmatch(r"in (\d+) (day|week|month|year)s?", t)
    if m:
        return today + relativedelta(**{m.group(2) + "s": int(m.group(1))})
    m = re.fullmatch(r"(\d+) (day|week|month|year)s? (?:from now|later|ago)", t)
    if m:
        sign = -1 if t.endswith("ago") else 1
        return today + relativedelta(**{m.group(2) + "s": sign * int(m.group(1))})
    if t in _WEEKDAYS:
        return today + timedelta(days=(_WEEKDAYS.index(t) - today.weekday()) % 7)
    try:
        a = _dp.parse(t, dayfirst=True, default=datetime(2001, 1, 1)).date()
        b = _dp.parse(t, dayfirst=True, default=datetime(2002, 1, 1)).date()
    except (ValueError, OverflowError, _dp.ParserError):
        return None
    if a.year != b.year:                                     # no year was given
        a = a.replace(year=today.year)
        if not past_ok and a < today:
            a = a.replace(year=today.year + 1)
    return a


def _nice(d: date) -> str:
    return f"{d.strftime('%A')}, {d.day} {d.strftime('%B %Y')}"


def _span(days: int) -> str:
    days = abs(days)
    if days < 14:
        return f"{days} day{'s' if days != 1 else ''}"
    weeks, rest = divmod(days, 7)
    if days < 60:
        return f"{days} days ({weeks} week{'s' if weeks != 1 else ''}" + (f" and {rest} day{'s' if rest != 1 else ''}" if rest else "") + ")"
    rd = relativedelta(_today() + timedelta(days=days), _today())
    parts = [f"{rd.years} year{'s' if rd.years != 1 else ''}" if rd.years else "",
             f"{rd.months} month{'s' if rd.months != 1 else ''}" if rd.months else "",
             f"{rd.days} day{'s' if rd.days != 1 else ''}" if rd.days else ""]
    return f"{days:,} days (about {', '.join(x for x in parts if x)})"


def date_math(parameters: dict = None, player=None, **_) -> str:
    p = parameters or {}
    action = str(p.get("action") or "days_until").lower().strip()
    today = _today()
    raw1, raw2 = str(p.get("date") or "").strip(), str(p.get("date2") or "").strip()

    def need(raw, name="date"):
        d = parse_date(raw, today, past_ok=action in ("days_since", "weekday", "age", "diff"))
        if d is None:
            raise ValueError(f"I couldn't understand the {name} “{raw}”. Try something like 15 August 2026 or next friday.")
        return d
    try:
        if action == "days_until":
            d = need(raw1)
            n = (d - today).days
            if n == 0:
                return f"That is today — {_nice(d)}."
            if n < 0:
                return f"{_nice(d)} was {_span(n)} ago."
            return f"{_span(n)} until {_nice(d)}."
        if action == "days_since":
            d = need(raw1)
            n = (today - d).days
            if n == 0:
                return "That is today."
            if n < 0:
                return f"{_nice(d)} is still {_span(n)} away."
            return f"It has been {_span(n)} since {_nice(d)}."
        if action == "weekday":
            d = need(raw1)
            return f"{d.day} {d.strftime('%B %Y')} is a {d.strftime('%A')}."
        if action == "diff":
            d1, d2 = need(raw1), need(raw2, "second date")
            n = (d2 - d1).days
            return f"There are {_span(n)} between {_nice(d1)} and {_nice(d2)}" + (" (the second is earlier)." if n < 0 else ".")
        if action == "age":
            d = need(raw1, "birth date")
            if d > today:
                return "That birth date is in the future."
            rd = relativedelta(today, d)
            nxt = d.replace(year=today.year)
            if nxt < today:
                nxt = nxt.replace(year=today.year + 1)
            return (f"Born {_nice(d)}: {rd.years} years, {rd.months} months and {rd.days} days old. "
                    f"The next birthday is in {(nxt - today).days} days.")
        if action == "add":
            base = parse_date(raw1, today, past_ok=True) if raw1 else today
            if base is None:
                return f"I couldn't understand the date “{raw1}”."
            try:
                amount = int(float(p.get("amount")))
            except (TypeError, ValueError):
                return "Tell me how many days, weeks, months or years to add (a negative number goes back)."
            unit = str(p.get("unit") or "days").lower().rstrip("s")
            if unit not in ("day", "week", "month", "year"):
                return "The unit must be days, weeks, months or years."
            res = base + relativedelta(**{unit + "s": amount})
            return f"{amount} {unit}{'s' if abs(amount) != 1 else ''} from {_nice(base)} is {_nice(res)}."
        return "Unknown action. Use days_until, days_since, weekday, diff, age or add."
    except ValueError as e:
        return str(e)


TOOL = {
    "name": "date_math",
    "description": (
        "Exact calendar arithmetic (works offline): 'how many days until 15 August' (days_until), 'how long "
        "since 1 January 2000' (days_since), 'what weekday is 26 Jan 2027' (weekday), 'what's the date 45 "
        "days from now' / '3 months after 10 March' (add), 'days between 12 March and 30 June' (diff), "
        "'how old is someone born 4 July 1999' (age). Use this instead of working dates out in your head."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "days_until | days_since | weekday | diff | age | add"},
            "date": {"type": "STRING", "description": "The date as said: '15 August 2026', 'tomorrow', 'next friday'"},
            "date2": {"type": "STRING", "description": "Second date, only for diff"},
            "amount": {"type": "NUMBER", "description": "For add: how many units (negative goes back)"},
            "unit": {"type": "STRING", "description": "For add: days | weeks | months | years"},
        },
        "required": ["action"],
    },
    "handler": date_math,
}
