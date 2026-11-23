"""
dictionary — what a word means, with an example ("define serendipity"). Needs the internet; no key.

Main source: Wiktionary's REST definitions (fast and reliable). If that has no entry or is down, the
free dictionaryapi.dev service is tried (it adds pronunciation and synonyms but is slower and
sometimes unavailable). At most two senses per part of speech are read so the answer can be spoken.
"""
from __future__ import annotations

import html
import re
import urllib.error
import urllib.parse

from actions import _net


def _article(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


def _plain(markup: str) -> str:
    text = re.sub(r"<[^>]+>", "", markup or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def format_wiktionary(word: str, data: dict, senses: int = 2) -> str | None:
    entries = data.get("en") or []
    out, shown = [word.capitalize() + "."], 0
    for entry in entries:
        defs = [d for d in entry.get("definitions", []) if _plain(d.get("definition", ""))]
        if not defs:
            continue
        joined = "; ".join(_plain(d["definition"]).rstrip(".") for d in defs[:senses])
        pos = (entry.get("partOfSpeech") or "").lower()
        out.append(f"As {_article(pos)} {pos}: {joined}." if pos else f"{joined}.")
        shown += 1
        if shown == 1:
            example = next((_plain(e) for d in defs for e in d.get("examples", []) if _plain(e)), "")
            if example:
                out.append(f"Example: “{example[:200]}”")
        if shown >= 3:
            break
    return " ".join(out) if shown else None


def _first_phonetic(entry: dict) -> str:
    if entry.get("phonetic"):
        return entry["phonetic"]
    return next((ph["text"] for ph in entry.get("phonetics", []) if ph.get("text")), "")


def format_entry(word: str, entries: list[dict], senses: int = 2) -> str:
    """dictionaryapi.dev format (fallback)."""
    entry = entries[0]
    out = [word.capitalize() + (f" {_first_phonetic(entry)}" if _first_phonetic(entry) else "") + "."]
    synonyms: list[str] = []
    for meaning in entry.get("meanings", [])[:3]:
        pos = meaning.get("partOfSpeech", "")
        defs = meaning.get("definitions", [])[:senses]
        if not defs:
            continue
        joined = "; ".join(d.get("definition", "").rstrip(".") for d in defs if d.get("definition"))
        out.append(f"As {_article(pos)} {pos}: {joined}." if pos else f"{joined}.")
        example = next((d["example"] for d in defs if d.get("example")), "")
        if example and len(out) <= 3:
            out.append(f"Example: “{example.strip()}”")
        synonyms += meaning.get("synonyms", []) + [s for d in defs for s in d.get("synonyms", [])]
    seen, uniq = set(), []
    for s in synonyms:
        if s.lower() not in seen and s.lower() != word.lower():
            seen.add(s.lower())
            uniq.append(s)
    if uniq:
        out.append("Similar: " + ", ".join(uniq[:5]) + ".")
    return " ".join(out)


def dictionary(parameters: dict = None, player=None, **_) -> str:
    word = re.sub(r"[^\w' -]", "", str((parameters or {}).get("word") or "")).strip().lower()
    if not word:
        return "Tell me which word to define."
    if len(word.split()) > 3:
        return "I can define a single word or a short phrase. Which word do you mean?"
    quoted = urllib.parse.quote(word)
    not_found = unreachable = False
    try:                                                            # 1. Wiktionary
        text = _net.get_json(f"https://en.wiktionary.org/api/rest_v1/page/definition/{quoted}", timeout=8)
        reply = format_wiktionary(word, text)
        if reply:
            return reply
        not_found = True
    except urllib.error.HTTPError as e:
        not_found = e.code == 404
        unreachable = e.code != 404
    except Exception:
        unreachable = True
    try:                                                            # 2. dictionaryapi.dev (extra chance)
        entries = _net.get_json(f"https://api.dictionaryapi.dev/api/v2/entries/en/{quoted}", timeout=6)
        if isinstance(entries, list) and entries:
            return format_entry(word, entries)
    except Exception:
        pass                                                        # flaky service: Wiktionary's answer stands
    if unreachable:
        return "I couldn't reach the dictionary right now. Check the internet connection, or ask me to search the web."
    return f"I couldn't find “{word}” in the dictionary. Check the spelling, or ask me to search the web."


TOOL = {
    "name": "dictionary",
    "description": (
        "Defines an English word: its meaning(s) and an example. Use for 'define serendipity', 'what does "
        "ephemeral mean', 'meaning of the word <x>'. For a name, place or concept use wikipedia instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {"word": {"type": "STRING", "description": "The word or short phrase to define"}},
        "required": ["word"],
    },
    "handler": dictionary,
}
