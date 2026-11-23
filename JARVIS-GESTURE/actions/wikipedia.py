"""
wikipedia — a short, sourced summary of any topic ("tell me about the Taj Mahal", "wikipedia black holes").

Uses Wikipedia's public REST API (no key, no extra package). The topic is first resolved with the
search endpoint, so "taj mahal" and "the tajmahal" both find the right article, then the page summary
is read. Disambiguation pages are reported as such instead of being read out as if they were an answer.
"""
from __future__ import annotations

import re
import urllib.parse

from actions import _net

_LANG = re.compile(r"^[a-z]{2,3}(-[a-z]{2,4})?$")


def _sentences(text: str, n: int) -> str:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9“\"'])", (text or "").strip())
    return " ".join(parts[:max(1, n)]).strip()


def _resolve(topic: str, lang: str) -> str | None:
    q = urllib.parse.urlencode({"action": "opensearch", "search": topic, "limit": 1, "namespace": 0, "format": "json"})
    data = _net.get_json(f"https://{lang}.wikipedia.org/w/api.php?{q}")
    titles = data[1] if isinstance(data, list) and len(data) > 1 else []
    return titles[0] if titles else None


def wikipedia(parameters: dict = None, player=None, **_) -> str:
    p = parameters or {}
    topic = re.sub(r"\s+", " ", str(p.get("topic") or "")).strip()
    if not topic:
        return "Tell me which topic to look up."
    lang = str(p.get("language") or "en").lower().strip()
    if not _LANG.match(lang):
        lang = "en"
    try:
        n = max(1, min(8, int(p.get("sentences") or 3)))
    except (TypeError, ValueError):
        n = 3
    try:
        title = _resolve(topic, lang)
        if not title:
            return f"I couldn't find a Wikipedia article for “{topic}”."
        data = _net.get_json(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/"
                             f"{urllib.parse.quote(title.replace(' ', '_'), safe='')}")
    except Exception as e:
        return f"I couldn't look up “{topic}” on Wikipedia: {_net.friendly_error(e)}."
    extract = (data.get("extract") or "").strip()
    url = (data.get("content_urls") or {}).get("desktop", {}).get("page", "")
    shown = data.get("title") or title
    if data.get("type") == "disambiguation":
        return (f"“{topic}” can mean several things on Wikipedia ({shown}). "
                f"Say which one you mean, for example “{topic} (something)”." + (f" Page: {url}" if url else ""))
    if not extract:
        return f"Wikipedia has a page called {shown}, but no summary I can read." + (f" {url}" if url else "")
    desc = (data.get("description") or "").strip()
    head = f"{shown}" + (f" — {desc}" if desc and desc.lower() not in extract.lower()[:len(desc) + 5] else "")
    return f"{head}. {_sentences(extract, n)}" + (f" (Wikipedia: {url})" if url else "")


TOOL = {
    "name": "wikipedia",
    "description": (
        "Gives a short, sourced summary of a topic from Wikipedia: 'tell me about the Taj Mahal', "
        "'wikipedia black holes', 'who was Ada Lovelace', 'what is photosynthesis'. Faster and more exact "
        "than a web search for people, places, things and concepts. Pass `language` (e.g. 'hi', 'fr') for "
        "another Wikipedia. Not for news, prices or anything recent - use web_search for those."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "topic": {"type": "STRING", "description": "What to look up, e.g. 'Taj Mahal'"},
            "sentences": {"type": "INTEGER", "description": "How many sentences to read (1-8, default 3)"},
            "language": {"type": "STRING", "description": "Wikipedia language code, default 'en'"},
        },
        "required": ["topic"],
    },
    "handler": wikipedia,
}
