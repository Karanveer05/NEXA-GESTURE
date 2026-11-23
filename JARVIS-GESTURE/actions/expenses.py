"""
expenses — a private spending log you can talk to. Works offline; the data stays on this PC.

    add      "I spent 250 on lunch"             → amount=250, category="food", note="lunch"
    list     "show this week's expenses"
    summary  "how much did I spend this month"  → total, per-category split, biggest purchase
    delete   "undo the last expense" / a specific id

Stored in memory/expenses.json (written atomically so a crash can't corrupt it). Amounts are in one
currency per entry (default INR, shown as ₹).
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


STORE = _base_dir() / "memory" / "expenses.json"
_SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "AUD": "A$", "CAD": "C$"}
_AUTO_CATEGORY = [
    ("food", r"lunch|dinner|breakfast|snack|food|restaurant|cafe|coffee|tea|pizza|burger|grocer|vegetable|fruit|swiggy|zomato|canteen|meal"),
    ("transport", r"uber|ola|taxi|cab|bus|metro|train|petrol|diesel|fuel|auto|rickshaw|parking|flight|ticket"),
    ("shopping", r"shirt|shoes|clothes|jeans|amazon|flipkart|mall|shopping|bought|gift"),
    ("bills", r"rent|electric|water bill|wifi|internet|recharge|phone bill|bill|insurance|emi|subscription"),
    ("health", r"doctor|medicine|pharmacy|hospital|gym|medical|dentist"),
    ("education", r"book|course|fees|tuition|stationery|exam|college|class"),
    ("entertainment", r"movie|netflix|game|spotify|concert|party|outing"),
]


def _today() -> date:
    """Seam for tests."""
    return date.today()


def _load() -> list[dict]:
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(items: list[dict]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(STORE.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STORE)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def money(amount: float, cur: str = "INR") -> str:
    sym = _SYMBOLS.get(cur.upper(), cur.upper() + " ")
    text = f"{amount:,.2f}".rstrip("0").rstrip(".") if abs(amount - round(amount)) > 1e-9 else f"{int(round(amount)):,}"
    return f"{sym}{text}"


def guess_category(note: str) -> str:
    low = (note or "").lower()
    for name, pattern in _AUTO_CATEGORY:
        if re.search(pattern, low):
            return name
    return "general"


def period_range(period: str, today: date | None = None) -> tuple[date | None, date | None, str]:
    """(start, end, label) inclusive. (None, None, 'all time') for no limit."""
    today = today or _today()
    p = re.sub(r"\s+", " ", (period or "this month").lower().strip())
    if p in ("today", "now"):
        return today, today, "today"
    if p == "yesterday":
        d = today - timedelta(days=1)
        return d, d, "yesterday"
    if p in ("week", "this week"):
        start = today - timedelta(days=today.weekday())
        return start, today, "this week"
    if p == "last week":
        start = today - timedelta(days=today.weekday() + 7)
        return start, start + timedelta(days=6), "last week"
    if p in ("month", "this month"):
        return today.replace(day=1), today, "this month"
    if p == "last month":
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end, "last month"
    if p in ("year", "this year"):
        return today.replace(month=1, day=1), today, "this year"
    if p in ("all", "all time", "ever", "everything", "total"):
        return None, None, "all time"
    m = re.fullmatch(r"(?:last|past) (\d+) days?", p)
    if m:
        return today - timedelta(days=int(m.group(1)) - 1), today, f"the last {m.group(1)} days"
    return today.replace(day=1), today, "this month"


def _in_range(item: dict, start, end) -> bool:
    try:
        d = date.fromisoformat(item["date"])
    except (KeyError, ValueError):
        return False
    return (start is None or d >= start) and (end is None or d <= end)


def _nice_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b')}"


def expenses(parameters: dict = None, player=None, **_) -> str:
    p = parameters or {}
    action = str(p.get("action") or "summary").lower().strip()
    items = _load()
    today = _today()

    if action == "add":
        try:
            amount = float(str(p.get("amount")).replace(",", ""))
        except (TypeError, ValueError):
            return "How much was it? Tell me the amount."
        if not (0 < amount < 1e9):
            return "The amount must be more than zero."
        note = re.sub(r"\s+", " ", str(p.get("note") or "")).strip()[:120]
        category = re.sub(r"\s+", " ", str(p.get("category") or "")).strip().lower()[:30] or guess_category(note)
        when = today
        if p.get("date"):
            try:
                when = date.fromisoformat(str(p["date"]))
            except ValueError:
                from actions.date_math import parse_date
                when = parse_date(str(p["date"]), today, past_ok=True) or today
        cur = str(p.get("currency") or "INR").upper()[:3]
        nid = max([i.get("id", 0) for i in items] + [0]) + 1
        items.append({"id": nid, "date": when.isoformat(), "amount": round(amount, 2), "category": category,
                      "note": note, "currency": cur})
        _save(items)
        start, end, _ = period_range("this month", today)
        month_total = sum(i["amount"] for i in items if _in_range(i, start, end) and i.get("currency", "INR") == cur)
        return (f"Logged {money(amount, cur)} under {category}" + (f" ({note})" if note else "") +
                f". That makes {money(month_total, cur)} this month.")

    if action in ("delete", "undo", "delete_last"):
        if not items:
            return "There are no expenses to remove."
        if p.get("id") not in (None, ""):
            try:
                target = int(p["id"])
            except (TypeError, ValueError):
                return "Give me the number of the expense to remove."
            hit = next((i for i in items if i.get("id") == target), None)
        else:
            hit = items[-1]
        if hit is None:
            return "I couldn't find that expense."
        items.remove(hit)
        _save(items)
        return f"Removed {money(hit['amount'], hit.get('currency', 'INR'))} ({hit.get('note') or hit['category']}, {_nice_date(hit['date'])})."

    start, end, label = period_range(p.get("period"), today)
    cat = str(p.get("category") or "").strip().lower()
    chosen = [i for i in items if _in_range(i, start, end) and (not cat or cat in i.get("category", ""))]
    if not chosen:
        return f"No expenses logged for {label}" + (f" in {cat}" if cat else "") + "."
    cur = chosen[-1].get("currency", "INR")
    chosen = [i for i in chosen if i.get("currency", "INR") == cur]
    total = sum(i["amount"] for i in chosen)

    if action == "list":
        rows = sorted(chosen, key=lambda i: (i["date"], i["id"]), reverse=True)[:15]
        lines = [f"#{i['id']} {_nice_date(i['date'])}: {money(i['amount'], cur)} — {i.get('note') or i['category']} [{i['category']}]"
                 for i in rows]
        more = f" (showing the latest {len(rows)} of {len(chosen)})" if len(chosen) > len(rows) else ""
        return f"{label.capitalize()}: {money(total, cur)} in {len(chosen)} entries{more}.\n" + "\n".join(lines)

    # summary
    by: dict[str, float] = {}
    for i in chosen:
        by[i["category"]] = by.get(i["category"], 0) + i["amount"]
    ranked = sorted(by.items(), key=lambda kv: kv[1], reverse=True)
    split = ", ".join(f"{k} {money(v, cur)} ({v / total * 100:.0f}%)" for k, v in ranked[:5])
    biggest = max(chosen, key=lambda i: i["amount"])
    days = max(1, ((end or today) - (start or date.fromisoformat(min(i['date'] for i in chosen)))).days + 1)
    return (f"{label.capitalize()} you spent {money(total, cur)} across {len(chosen)} entries "
            f"(about {money(int(total / days + 0.5), cur)} a day). By category: {split}. "
            f"Biggest: {money(biggest['amount'], cur)} on {biggest.get('note') or biggest['category']} "
            f"({_nice_date(biggest['date'])}).")


TOOL = {
    "name": "expenses",
    "description": (
        "A private spending tracker stored on this PC. Use for 'I spent 250 on lunch', 'log 1200 for "
        "petrol', 'how much did I spend this month / this week / today', 'show my expenses', 'what did I "
        "spend on food', 'undo the last expense'. action=add needs amount (+ note, optional category); "
        "list / summary take period (today, yesterday, this week, last week, this month, last month, this "
        "year, all) and an optional category. Works offline. Not for bank accounts or budgets in other apps."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "add | list | summary (default) | delete (last, or by id)"},
            "amount": {"type": "NUMBER", "description": "For add: how much, e.g. 250"},
            "note": {"type": "STRING", "description": "For add: what it was for, e.g. 'lunch'"},
            "category": {"type": "STRING", "description": "Optional category (food, transport, bills …); guessed from the note if omitted"},
            "period": {"type": "STRING", "description": "today | yesterday | this week | last week | this month | last month | this year | all"},
            "date": {"type": "STRING", "description": "For add: when it happened if not today (e.g. 'yesterday', '2026-10-05')"},
            "currency": {"type": "STRING", "description": "3-letter code, default INR"},
            "id": {"type": "INTEGER", "description": "For delete: the entry number from the list"},
        },
        "required": [],
    },
    "handler": expenses,
}
