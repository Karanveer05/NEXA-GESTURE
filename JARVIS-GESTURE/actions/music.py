"""
music — play a song by name ("play Blood song by Amrit Ravi").

Why this exists: the Spotify tool can only *open* a track's page in the Spotify app; the Store version
of Spotify does not start playing it, and the offline assistant had no "play a song" skill at all
(it said "that needs the internet"). This tool needs no API key and no extra package:

  1. SEARCH — YouTube's own results page, read with the standard library.
  2. PICK   — the best match, scored on the words of the title/channel (fuzzy, so "Ravi" finds
              "Raavi"), official/audio versions, a song-like length and popularity. Covers,
              remixes, reactions, karaoke and the like are pushed down.
  3. PLAY   — open the video in the default browser, which starts it by itself.

"on Spotify" in the request (or source="spotify") tries the Spotify app first and falls back to
YouTube — saying so — when Spotify does not actually start the song.

BROWSERS BLOCK AUTOPLAY (Brave, Chrome and Edge often open the video paused), so opening the page is
not enough. After opening it the tool LISTENS: Windows exposes the loudness of every app's audio, so
"is the browser making sound?" can really be answered (pycaw). If it is silent, it
    1. brings the YouTube tab to the front and presses YouTube's play key (K),
    2. if still silent, clicks the middle of the video player (a real click is a user gesture),
and re-checks after each step. It says "playing" only when sound was actually heard; otherwise it
says plainly that it could not start it.
"""
from __future__ import annotations

import difflib
import json
import math
import re
import unicodedata
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass, field

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/120.0 Safari/537.36")
_TIMEOUT = 12

# words that say how the user asked, not what they asked for
_FILLER = {
    "play", "put", "on", "the", "a", "an", "some", "song", "songs", "track", "tracks", "music", "video",
    "audio", "please", "by", "from", "of", "in", "youtube", "spotify", "hey", "nexa", "can", "could",
    "would", "you", "for", "me", "to", "listen", "hear", "i", "want", "start", "playing", "new", "latest",
    "using", "with", "via", "app", "browser", "my", "that", "this", "it", "and",
}
_SOURCE = re.compile(r"\b(?:on|in|using|with|via|from)\s+(?:the\s+)?(spotify|youtube|you tube)\b", re.I)
# things that make a result a different recording than the one asked for
_BAD = ("cover", "remix", "reaction", "karaoke", "tutorial", "status", "shorts", "mashup", "slowed",
        "reverb", "8d", "nightcore", "instrumental", "ringtone", "how to", "scene", "review", "trailer")
_GOOD = ("official", "audio", "video song", "full song", "lyrical", "topic", "music video")


@dataclass
class Request:
    song: str = ""
    artist: str = ""
    source: str = "auto"            # auto | youtube | spotify
    terms: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(x for x in (self.song, self.artist) if x).strip()


@dataclass
class Result:
    video_id: str
    title: str
    channel: str
    seconds: int
    views: int
    score: float = 0.0
    matched: float = 0.0            # fraction of the asked-for words found (0..1)

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}&autoplay=1"

    @property
    def length(self) -> str:
        m, s = divmod(self.seconds, 60)
        return f"{m}:{s:02d}" if self.seconds else ""


# ── understanding the request ────────────────────────────────────────────────

def _fold(text: str) -> str:
    """Lower-case, accents removed, only letters/digits/spaces."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower())


def _tokens(text: str) -> list[str]:
    return _fold(text).split()


def parse_request(song: str = "", artist: str = "", query: str = "", source: str = "") -> Request:
    """Turn what was said into a search. `query` is the request as spoken, e.g.
    'blood song by amrit ravi on youtube'."""
    song, artist, query = (song or "").strip(), (artist or "").strip(), (query or "").strip()
    src = (source or "").strip().lower().replace(" ", "")
    if src not in ("spotify", "youtube"):
        src = "auto"
    if query:
        m = _SOURCE.search(query)
        if m:
            if src == "auto":
                src = m.group(1).lower().replace(" ", "")
            query = _SOURCE.sub(" ", query)
        if not (song or artist):
            parts = re.split(r"\s+by\s+", query, maxsplit=1, flags=re.I)
            song = parts[0]
            artist = parts[1] if len(parts) > 1 else ""
    terms = [t for t in _tokens(f"{song} {artist}") if t not in _FILLER]
    clean = lambda s: " ".join(t for t in _tokens(s) if t not in _FILLER)
    return Request(song=clean(song), artist=clean(artist), source=src, terms=terms)


# ── searching YouTube ────────────────────────────────────────────────────────

def _fetch_html(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9",
                                               "Cookie": "CONSENT=YES+1"})
    return urllib.request.urlopen(req, timeout=_TIMEOUT).read().decode("utf-8", "replace")


def _walk(obj):
    if isinstance(obj, dict):
        if "videoRenderer" in obj:
            yield obj["videoRenderer"]
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def _runs(node) -> str:
    if not isinstance(node, dict):
        return ""
    if "simpleText" in node:
        return node["simpleText"]
    return "".join(r.get("text", "") for r in node.get("runs", []))


def _seconds(text: str) -> int:
    parts = [int(p) for p in re.findall(r"\d+", text or "")]
    total = 0
    for p in parts:
        total = total * 60 + p
    return total if len(parts) <= 3 else 0


def _views(text: str) -> int:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else 0


def parse_results(html: str, limit: int = 12) -> list[Result]:
    m = re.search(r"var ytInitialData\s*=\s*(\{.*?\});\s*</script>", html, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return []
    out = []
    for v in _walk(data):
        vid = v.get("videoId")
        title = _runs(v.get("title"))
        if not vid or not title:
            continue
        out.append(Result(vid, title, _runs(v.get("ownerText")), _seconds(_runs(v.get("lengthText"))),
                          _views(_runs(v.get("viewCountText")))))
        if len(out) >= limit:
            break
    return out


def search_youtube(text: str) -> list[Result]:
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(text)
    return parse_results(_fetch_html(url))


# ── choosing the right one ───────────────────────────────────────────────────

def _word_match(term: str, haystack: list[str]) -> float:
    """1 if the word is there (fuzzy: 'ravi' ~ 'raavi'), partial for a close-ish spelling, else 0."""
    best = 0.0
    for h in haystack:
        if term == h:
            return 1.0
        if len(term) >= 4 and (h.startswith(term) or term.startswith(h)) and len(h) >= 4:
            best = max(best, 0.9)
        r = difflib.SequenceMatcher(None, term, h).ratio()
        best = max(best, r if r >= 0.8 else 0.0)
    return best


def score(result: Result, req: Request) -> Result:
    hay = _tokens(result.title + " " + result.channel)
    title_low = _fold(result.title + " " + result.channel)
    terms = req.terms or _tokens(req.text)
    matched = (sum(_word_match(t, hay) for t in terms) / len(terms)) if terms else 0.0
    s = matched * 70
    s += 12 if "official" in title_low else 0
    s += 8 if any(g in title_low for g in _GOOD) else 0
    asked = _fold(req.text)
    s -= 25 if any(b in title_low and b not in asked for b in _BAD) else 0
    if 90 <= result.seconds <= 480:
        s += 6
    elif result.seconds > 600:
        s -= 20
    elif 0 < result.seconds < 40:
        s -= 15
    s += min(12.0, math.log10(result.views + 1) * 1.6)          # popularity breaks ties
    result.score, result.matched = s, matched
    return result


def best_match(results: list[Result], req: Request) -> Result | None:
    ranked = sorted((score(r, req) for r in results), key=lambda r: r.score, reverse=True)
    return ranked[0] if ranked else None


# ── making the browser actually play ─────────────────────────────────────────

_BROWSER_EXES = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe", "vivaldi.exe",
                 "arc.exe", "chromium.exe"}
_SOUND = 0.002                      # audio peak (0..1) above which we call it "playing"


def browser_audio_peak():
    """Loudest current audio level (0..1) of any browser, or None when it cannot be measured."""
    try:
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            pass
        from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
        peak = 0.0
        for sess in AudioUtilities.GetAllSessions():
            proc = sess.Process
            if proc is not None and proc.name().lower() in _BROWSER_EXES:
                peak = max(peak, sess._ctl.QueryInterface(IAudioMeterInformation).GetPeakValue())
        return peak
    except Exception:
        return None


def _wait_for_sound(seconds: float, step: float = 0.4):
    """True once a browser is audible, False if it stayed silent, None if audio can't be measured."""
    import time
    end = time.time() + seconds
    while True:
        peak = browser_audio_peak()
        if peak is None:
            return None
        if peak > _SOUND:
            return True
        if time.time() >= end:
            return False
        time.sleep(step)


def _find_youtube_window(title: str = ""):
    """(hwnd, (left, top, right, bottom)) of a visible browser window showing YouTube, or None."""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        found = []
        words = [w for w in _tokens(title) if len(w) > 2][:3]

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum(hwnd, _):
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            t = buf.value
            if "youtube" in t.lower():
                rect = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                entry = (hwnd, (rect.left, rect.top, rect.right, rect.bottom))
                if words and any(w in _fold(t) for w in words):
                    found.insert(0, entry)               # the window showing OUR video comes first
                else:
                    found.append(entry)
            return True
        user32.EnumWindows(enum, 0)
        return found[0] if found else None
    except Exception:
        return None


def _focus_window(hwnd) -> bool:
    try:
        import ctypes
        import time
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 9)                           # SW_RESTORE if minimised
        user32.keybd_event(0x12, 0, 0, 0)                    # tap Alt: lets us take the foreground
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.4)
        return user32.GetForegroundWindow() == hwnd
    except Exception:
        return False


def _press_key(key: str) -> None:
    import pyautogui
    pyautogui.press(key)


def _click_at(x: int, y: int) -> None:
    import pyautogui
    pyautogui.click(x, y)


def _player_point(rect) -> tuple[int, int]:
    """Where the video is on a YouTube watch page: the left ~2/3, just under the header."""
    left, top, right, bottom = rect
    w, h = right - left, bottom - top
    return int(left + w * 0.33), int(top + h * 0.38)


def start_in_browser(video_title: str = "") -> tuple[str, str]:
    """
    Make sure the video that was just opened is really making sound.
    Returns (state, how): state is 'playing' | 'unconfirmed' | 'silent'.
      playing     sound heard            how: 'autoplay' | 'play key' | 'click'
      unconfirmed audio can't be measured on this PC
      silent      we tried everything and the browser is still silent
    """
    heard = _wait_for_sound(7)
    if heard is None:
        return "unconfirmed", ""
    if heard:
        return "playing", "autoplay"

    win = _find_youtube_window(video_title)
    if win is None:
        return "silent", "I couldn't find the browser window showing YouTube"
    hwnd, rect = win
    if not _focus_window(hwnd):
        return "silent", "I couldn't bring the browser window to the front"
    try:
        _press_key("k")                                      # YouTube: K = play/pause
    except Exception:
        pass
    if _wait_for_sound(4):
        return "playing", "play key"
    try:                                                     # a real click counts as a user gesture
        win = _find_youtube_window(video_title) or win
        _click_at(*_player_point(win[1]))
    except Exception:
        pass
    if _wait_for_sound(4):
        return "playing", "click"
    return "silent", "the browser kept blocking playback"


# ── the tool ─────────────────────────────────────────────────────────────────

def _open(url: str) -> bool:
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def _log(player, text: str) -> None:
    if player is not None:
        try:
            player.write_log(f"NEXA: {text}")
        except Exception:
            pass


def _play_youtube(req: Request, player=None, prefix: str = "") -> str:
    text = req.text
    try:
        results = search_youtube(text)
    except Exception as e:
        return (f"{prefix}I couldn't reach YouTube to look for “{text}” "
                f"({type(e).__name__}). Check the internet connection and try again.")
    best = best_match(results, req)
    if best is None or best.matched < 0.34:
        _open("https://www.youtube.com/results?search_query=" + urllib.parse.quote(text))
        return (f"{prefix}I couldn't find a close match for “{text}”, so I opened YouTube's search "
                "results for it. Pick the one you want.")
    if not _open(best.url):
        return f"{prefix}I found “{best.title}” but couldn't open the browser. Link: {best.url}"
    by = f" by {best.channel}" if best.channel else ""
    note = "" if best.matched >= 0.9 else " (the closest match)"
    what = f"“{best.title}”{by}{note}"
    state, how = start_in_browser(best.title)
    if state == "playing":
        extra = {"autoplay": "", "play key": " (your browser blocked autoplay, so I pressed play)",
                 "click": " (your browser blocked autoplay, so I clicked play)"}.get(how, "")
        msg = f"{prefix}Playing {what} on YouTube{extra}."
    elif state == "unconfirmed":
        msg = (f"{prefix}Opened {what} on YouTube in your browser. I can't hear the browser on this PC, so "
               "I can't tell whether it started — press play if it did not.")
    else:
        msg = (f"{prefix}I opened {what} on YouTube, but it is not playing: {how}. "
               f"Click the video once to start it. Link: {best.url}")
    _log(player, msg)
    return msg


def _play_spotify(req: Request, player=None) -> str:
    from actions import spotify
    try:
        out = str(spotify.spotify({"action": "play", "song": req.song, "artist": req.artist,
                                   "query": "" if (req.song or req.artist) else req.text}, player=player))
    except Exception as e:                                  # Spotify missing, window not found, …
        out = f"Spotify error: {type(e).__name__}: {e}"
    if out.startswith("Playing") or "already playing" in out:
        return out
    return _play_youtube(req, player, prefix="Spotify couldn't start it, so I used YouTube instead. ")


def play_music(parameters: dict = None, player=None, **_) -> str:
    p = parameters or {}
    try:
        req = parse_request(p.get("song", ""), p.get("artist", ""), p.get("query", ""), p.get("source", ""))
        if not req.terms:
            return "Tell me which song to play — for example “play Blood by Amrit Ravi”."
        if req.source == "spotify":
            return _play_spotify(req, player)
        return _play_youtube(req, player)
    except Exception as e:
        return f"Sir, I couldn't play that: {type(e).__name__}: {e}"


TOOL = {
    "name": "play_music",
    "description": (
        "Plays a song by name: 'play Blood song by Amrit Ravi', 'play Despacito', 'put on <song>', "
        "'play <song> on YouTube'. Searches YouTube, picks the best match and opens it in the browser "
        "so it starts by itself; works without any app signed in. Use this for ANY 'play <song>' "
        "request unless the user says to use Spotify. If they say 'on Spotify', pass source='spotify' "
        "(it tries the Spotify app and falls back to YouTube, and says so). For pause / resume / next / "
        "previous use the spotify tool or media keys instead. It checks the browser's audio and presses "
        "play if the browser blocked autoplay; the result says whether sound was really heard."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "song": {"type": "STRING", "description": "The song name, e.g. 'Blood'"},
            "artist": {"type": "STRING", "description": "The artist, e.g. 'Amrit Ravi'"},
            "query": {"type": "STRING", "description": "The request as said, if it doesn't split into song and artist"},
            "source": {"type": "STRING", "description": "auto (default) | youtube | spotify"},
        },
        "required": [],
    },
    "handler": play_music,
}
