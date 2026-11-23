"""
actions/music.py — "play <song>". YouTube is replaced by canned data and the browser by a recorder,
so nothing here touches the network or opens a window.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from actions import music  # noqa: E402


def video(vid, title, channel, length="3:20", views="1,000 views"):
    return {"videoRenderer": {
        "videoId": vid,
        "title": {"runs": [{"text": title}]},
        "ownerText": {"runs": [{"text": channel}]},
        "lengthText": {"simpleText": length},
        "viewCountText": {"simpleText": views},
    }}


def page(*videos):
    data = {"contents": {"sectionListRenderer": {"contents": [{"itemSectionRenderer": {"contents": list(videos)}}]}}}
    return f"<html><script>var ytInitialData = {json.dumps(data)};</script></html>"


# The real top results YouTube returned for "blood song amrit ravi" (title/channel/length/views as seen).
REAL = page(
    video("30e0wKezaNk", "Blood | Video Song | Amrit Raavi | Gurdarshan Dhuri | New Punjabi Song 2021 | Saa Music Productions",
          "Saa Music Productions", "3:20", "313,226 views"),
    video("S2wz_G0obQM", "Blood Wich Tu - Amrit Maan | Neeru Bajwa | Aate Di Chidi | Latest Punjabi Songs 2018",
          "Lokdhun Punjabi", "2:32", "9,613,428 views"),
    video("Hz3LCDndYR0", "BLOOD FLOW (Official Video)| G Amrit | New Punjabi Song 2025 | Gocrazy Music",
          "Musicpb10", "2:50", "53,687 views"),
    video("3n22iZ-C9zg", "BLOOD | AMRIT RAAVI | BLOOD | SUKHBIR DHURI | GURDARSHAN DHURI | KING ENTERTAINMENT TV",
          "KING ENTERTAINMENT TV", "2:24", "87 views"),
    video("AWWOjPs8EU4", "Blood", "Jugraj Sandhu - Topic", "2:54", "13,079 views"),
    video("8Ss0WwM553U", "JATT DA BLOOD (OFFICIAL VIDEO) | MANKIRT AULAKH", "Crown Records", "3:04", "114,918,768 views"),
)


@pytest.fixture()
def net(monkeypatch):
    """Fake YouTube + fake browser. `net.opened` lists every URL the browser was asked to open."""
    class Net:
        html = REAL
        opened = []
        fail = None
        fetched = []
        start = ("playing", "autoplay")        # what start_in_browser() reports
    n = Net()
    n.opened = []
    n.fetched = []

    def fetch(url):
        n.fetched.append(url)
        if n.fail:
            raise n.fail
        return n.html
    monkeypatch.setattr(music, "_fetch_html", fetch)
    monkeypatch.setattr(music.webbrowser, "open", lambda url: n.opened.append(url) or True)
    monkeypatch.setattr(music, "start_in_browser", lambda title="": n.start)   # no real audio/keys/mouse
    return n


# ── understanding the request ────────────────────────────────────────────────

@pytest.mark.parametrize("query,song,artist,source", [
    ("blood song by amrit ravi", "blood", "amrit ravi", "auto"),
    ("Blood by Amrit Ravi on spotify", "blood", "amrit ravi", "spotify"),
    ("the song blood by amrit ravi on youtube", "blood", "amrit ravi", "youtube"),
    ("despacito", "despacito", "", "auto"),
    ("Despacito, please", "despacito", "", "auto"),
])
def test_parse_request(query, song, artist, source):
    r = music.parse_request(query=query)
    assert (r.song, r.artist, r.source) == (song, artist, source)


@pytest.mark.parametrize("query", ["some music", "a song", "the new song", "music", "", "please"])
def test_vague_requests_have_no_song(query):
    assert music.parse_request(query=query).terms == []


def test_explicit_song_and_artist_arguments():
    r = music.parse_request(song="Blood", artist="Amrit Ravi", source="Spotify")
    assert (r.song, r.artist, r.source) == ("blood", "amrit ravi", "spotify")
    assert music.parse_request(source="nonsense").source == "auto"


def test_accents_and_punctuation_are_ignored():
    assert music.parse_request(query="Café del Mar!!!").terms == ["cafe", "del", "mar"]


# ── reading + ranking results ────────────────────────────────────────────────

def test_parse_results_reads_title_channel_length_views():
    res = music.parse_results(REAL)
    assert len(res) == 6 and res[0].video_id == "30e0wKezaNk"
    assert res[0].seconds == 200 and res[0].views == 313226 and res[0].length == "3:20"
    assert res[0].url == "https://www.youtube.com/watch?v=30e0wKezaNk&autoplay=1"


def test_parse_results_survives_garbage():
    assert music.parse_results("<html>nothing here</html>") == []
    assert music.parse_results("var ytInitialData = {broken json};</script>") == []


def test_the_real_example_picks_amrit_raavi_even_though_it_is_spelled_ravi():
    req = music.parse_request(query="blood song by amrit ravi")
    best = music.best_match(music.parse_results(REAL), req)
    assert best.video_id == "30e0wKezaNk"
    assert best.matched > 0.9                                  # 'ravi' ~ 'raavi'


def test_popular_wrong_artist_does_not_beat_the_right_one():
    req = music.parse_request(query="blood by amrit ravi")
    best = music.best_match(music.parse_results(REAL), req)
    assert best.video_id != "8Ss0WwM553U"                      # 114 M views, wrong artist


def test_covers_remixes_and_long_mixes_are_pushed_down():
    html = page(
        video("cover1", "Blood - Amrit Raavi (cover by someone)", "Random", "3:20", "5,000,000 views"),
        video("remix1", "Blood Amrit Raavi remix slowed reverb", "DJ", "3:20", "9,000,000 views"),
        video("mix1", "Blood Amrit Raavi non-stop 2 hour mix", "Mixer", "120:00", "8,000,000 views"),
        video("real1", "Blood | Amrit Raavi | Official Audio", "Label", "3:10", "20,000 views"),
    )
    best = music.best_match(music.parse_results(html), music.parse_request(query="blood by amrit ravi"))
    assert best.video_id == "real1"


def test_a_remix_is_allowed_when_the_user_asked_for_it():
    html = page(video("a", "Blood - Amrit Raavi", "Label", "3:10", "1,000 views"),
                video("b", "Blood - Amrit Raavi (Official Remix)", "Label", "3:10", "1,000 views"))
    best = music.best_match(music.parse_results(html), music.parse_request(query="blood remix by amrit ravi"))
    assert best.video_id == "b"


# ── the tool ─────────────────────────────────────────────────────────────────

def test_play_opens_the_best_video_in_the_browser(net):
    out = music.play_music({"query": "blood song by amrit ravi"})
    assert net.opened == ["https://www.youtube.com/watch?v=30e0wKezaNk&autoplay=1"]
    assert "Amrit Raavi" in out and out.startswith("Playing") and "on YouTube" in out
    assert "search_query=blood%20amrit%20ravi" in net.fetched[0]


def test_it_only_claims_playing_when_sound_was_heard(net):
    net.start = ("unconfirmed", "")
    out = music.play_music({"song": "Blood", "artist": "Amrit Ravi"})
    assert not out.startswith("Playing") and "can't tell whether it started" in out
    net.start = ("silent", "the browser kept blocking playback")
    out = music.play_music({"song": "Blood", "artist": "Amrit Ravi"})
    assert not out.startswith("Playing") and "not playing" in out and "kept blocking" in out
    assert "youtube.com/watch?v=30e0wKezaNk" in out                 # the link is given for a manual click


def test_it_says_when_it_had_to_press_play_or_click(net):
    net.start = ("playing", "play key")
    assert "blocked autoplay, so I pressed play" in music.play_music({"song": "Blood", "artist": "Amrit Ravi"})
    net.start = ("playing", "click")
    assert "so I clicked play" in music.play_music({"song": "Blood", "artist": "Amrit Ravi"})


def test_song_and_artist_arguments_work_like_a_spoken_query(net):
    music.play_music({"song": "Blood", "artist": "Amrit Ravi"})
    assert net.opened == ["https://www.youtube.com/watch?v=30e0wKezaNk&autoplay=1"]


def test_no_close_match_opens_the_search_page_and_says_so(net):
    net.html = page(video("x", "Completely unrelated cooking tutorial", "Chef", "10:00", "500 views"))
    out = music.play_music({"query": "blood song by amrit ravi"})
    assert net.opened == ["https://www.youtube.com/results?search_query=blood%20amrit%20ravi"]
    assert "couldn't find a close match" in out


def test_closest_match_is_labelled_when_most_of_it_matches(net):
    net.html = page(video("y", "Blood | Amrit Singh", "Label", "3:00", "9,000 views"))     # 2 of 3 words
    out = music.play_music({"query": "blood by amrit ravi"})
    assert net.opened == ["https://www.youtube.com/watch?v=y&autoplay=1"] and "closest match" in out


def test_a_result_matching_only_one_word_is_not_good_enough(net):
    net.html = page(video("z", "Blood | Sandhu", "Label", "3:00", "9,000 views"))          # only 'blood'
    out = music.play_music({"query": "blood by amrit ravi"})
    assert net.opened[0].startswith("https://www.youtube.com/results?search_query=")
    assert "couldn't find a close match" in out


def test_network_failure_is_reported_kindly_and_nothing_is_opened(net):
    net.fail = OSError("no route to host")
    out = music.play_music({"query": "blood by amrit ravi"})
    assert net.opened == [] and "couldn't reach YouTube" in out and "OSError" in out


def test_browser_failure_gives_the_link(net, monkeypatch):
    monkeypatch.setattr(music.webbrowser, "open", lambda url: False)
    out = music.play_music({"query": "blood by amrit ravi"})
    assert "youtube.com/watch?v=30e0wKezaNk" in out and "couldn't open the browser" in out


def test_empty_request_asks_which_song(net):
    out = music.play_music({"query": "some music"})
    assert "which song" in out.lower() and net.fetched == []
    assert "which song" in music.play_music({}).lower()


def test_the_tool_never_raises(net, monkeypatch):
    monkeypatch.setattr(music, "search_youtube", lambda t: 1 / 0)
    assert isinstance(music.play_music({"query": "blood by amrit ravi"}), str)
    assert isinstance(music.play_music(None), str)


def test_the_player_log_receives_the_result(net):
    class P:
        logs = []
        def write_log(self, t): self.logs.append(t)
    p = P()
    music.play_music({"query": "blood by amrit ravi"}, player=p)
    assert p.logs and "Playing" in p.logs[0]


# ── Spotify first, YouTube as the honest fallback ────────────────────────────

def test_spotify_that_really_plays_is_trusted(net, monkeypatch):
    from actions import spotify
    monkeypatch.setattr(spotify, "spotify", lambda params, player=None, **k: "Playing Amrit Raavi - Blood on Spotify. (5s)")
    out = music.play_music({"query": "blood by amrit ravi on spotify"})
    assert out.startswith("Playing") and net.opened == []


def test_spotify_that_only_opens_the_page_falls_back_to_youtube(net, monkeypatch):
    from actions import spotify
    monkeypatch.setattr(spotify, "spotify", lambda params, player=None, **k:
                        "I opened Blood Song by Amrit Ravi in Spotify, but it is still playing Ravi Basrur - Blood.")
    out = music.play_music({"query": "blood by amrit ravi", "source": "spotify"})
    assert out.startswith("Spotify couldn't start it, so I used YouTube instead.")
    assert net.opened == ["https://www.youtube.com/watch?v=30e0wKezaNk&autoplay=1"]


def test_spotify_crash_falls_back_to_youtube(net, monkeypatch):
    from actions import spotify

    def boom(params, player=None, **k):
        raise RuntimeError("window not found")
    monkeypatch.setattr(spotify, "spotify", boom)
    out = music.play_music({"query": "blood by amrit ravi on spotify"})
    assert "used YouTube instead" in out and net.opened


def test_spotify_is_not_touched_unless_asked(net, monkeypatch):
    from actions import spotify
    monkeypatch.setattr(spotify, "spotify", lambda *a, **k: pytest.fail("Spotify must not be used by default"))
    music.play_music({"query": "blood by amrit ravi"})


# ── registration with Nexa's own loaders ───────────────────────────────────

def test_nexa_action_loader_accepts_the_tool():
    from core.action_loader import discover_actions
    msgs = []
    reg = discover_actions(ROOT / "actions", set(), logger=msgs.append)
    assert reg.has("play_music"), msgs
    decl = [d for d in reg.get_tool_declarations() if d["name"] == "play_music"][0]
    assert set(decl["parameters"]["properties"]) == {"song", "artist", "query", "source"}


# ── the offline assistant (works without Gemini, needs only the internet) ────

@pytest.fixture()
def skills(monkeypatch):
    from core.offline_skills import Skills
    s = Skills()
    s.calls = []
    monkeypatch.setattr(Skills, "_internet", staticmethod(lambda: True))
    monkeypatch.setattr(s, "_tool", lambda module, func, params, **kw:
                        (s.calls.append((module, func, params)), "Opened it.")[1])
    return s


def test_offline_assistant_plays_the_exact_request_from_the_report(skills):
    assert skills.try_handle("play blood song by amrit ravi") == "Opened it."
    assert skills.calls == [("music", "play_music", {"query": "blood song by amrit ravi"})]


@pytest.mark.parametrize("said", [
    "Play Blood song by Amrit Ravi", "hey nexa play blood song by amrit ravi", "can you play blood by amrit ravi",
    "put on blood by amrit ravi", "listen to blood by amrit ravi", "play despacito", "play blood by amrit ravi on spotify",
])
def test_offline_phrasings_that_should_play(skills, said):
    assert skills.try_handle(said) == "Opened it." and skills.calls[0][0:2] == ("music", "play_music")


@pytest.mark.parametrize("said", ["play some music", "play music", "play", "play the song", "play a song"])
def test_vague_play_requests_are_not_treated_as_a_song(skills, said):
    out = skills.try_handle(said)
    assert not any(c[0] == "music" for c in skills.calls), (said, skills.calls)


def test_media_keys_still_win_for_play_pause_next(skills):
    skills.try_handle("pause the music"); skills.try_handle("next song"); skills.try_handle("play the music")
    assert [c[0] for c in skills.calls] == ["spotify", "spotify", "spotify"]


def test_without_internet_the_song_skill_steps_aside(skills, monkeypatch):
    from core.offline_skills import Skills
    monkeypatch.setattr(Skills, "_internet", staticmethod(lambda: False))
    assert skills.try_handle("play blood song by amrit ravi") is None
    assert skills.calls == []


def test_full_offline_assistant_now_plays_instead_of_refusing(monkeypatch):
    from core.offline_assistant import OfflineAssistant
    from core.offline_skills import Skills
    monkeypatch.setattr(Skills, "_internet", staticmethod(lambda: True))
    seen = []
    monkeypatch.setattr(Skills, "_tool", lambda self, module, func, params, **kw:
                        (seen.append((module, params)), "Opened “Blood” on YouTube.")[1])
    reply = OfflineAssistant().handle("play blood song by amrit ravi")
    assert reply == "Opened “Blood” on YouTube." and "needs the internet" not in reply
    assert seen == [("music", {"query": "blood song by amrit ravi"})]


def test_the_old_refusal_is_kept_for_vague_requests_and_when_offline(monkeypatch):
    from core.offline_assistant import OfflineAssistant
    from core.offline_skills import Skills
    monkeypatch.setattr(Skills, "_internet", staticmethod(lambda: False))
    a = OfflineAssistant()
    assert "needs the internet" in a.handle("play blood song by amrit ravi")
    monkeypatch.setattr(Skills, "_internet", staticmethod(lambda: True))
    assert "needs the internet" in a.handle("play some music")


# ── making the browser actually start (autoplay is often blocked) ────────────

class Rig:
    """Scripted stand-ins for the audio meter, the window finder, focus, keyboard and mouse."""

    def __init__(self, monkeypatch, sounds, window=((100, 50, 1100, 750)), focus=True):
        self.sounds = list(sounds)
        self.keys, self.clicks, self.focused = [], [], []
        monkeypatch.setattr(music, "_wait_for_sound", lambda seconds, step=0.4: self.sounds.pop(0))
        monkeypatch.setattr(music, "_find_youtube_window", lambda title="": (7, window) if window else None)
        monkeypatch.setattr(music, "_focus_window", lambda hwnd: self.focused.append(hwnd) or focus)
        monkeypatch.setattr(music, "_press_key", lambda k: self.keys.append(k))
        monkeypatch.setattr(music, "_click_at", lambda x, y: self.clicks.append((x, y)))


def test_autoplay_that_works_needs_no_key_or_click(monkeypatch):
    rig = Rig(monkeypatch, [True])
    assert music.start_in_browser("Blood") == ("playing", "autoplay")
    assert rig.keys == [] and rig.clicks == [] and rig.focused == []


def test_blocked_autoplay_is_fixed_with_the_play_key(monkeypatch):
    rig = Rig(monkeypatch, [False, True])
    assert music.start_in_browser("Blood") == ("playing", "play key")
    assert rig.focused == [7] and rig.keys == ["k"] and rig.clicks == []


def test_if_the_key_does_not_help_it_clicks_the_player(monkeypatch):
    rig = Rig(monkeypatch, [False, False, True])
    assert music.start_in_browser("Blood") == ("playing", "click")
    assert rig.keys == ["k"] and len(rig.clicks) == 1
    x, y = rig.clicks[0]
    assert 100 < x < 1100 and 50 < y < 750                          # inside the browser window


def test_when_nothing_works_it_says_silent_and_does_not_keep_hammering(monkeypatch):
    rig = Rig(monkeypatch, [False, False, False])
    state, how = music.start_in_browser("Blood")
    assert state == "silent" and "blocking" in how
    assert rig.keys == ["k"] and len(rig.clicks) == 1               # one key, one click — no more


def test_never_presses_keys_or_clicks_if_the_youtube_window_was_not_found(monkeypatch):
    rig = Rig(monkeypatch, [False], window=None)
    state, how = music.start_in_browser("Blood")
    assert state == "silent" and "couldn't find" in how
    assert rig.keys == [] and rig.clicks == []


def test_never_types_into_another_app_when_focus_could_not_be_taken(monkeypatch):
    """SAFETY: if the browser could not be brought to the front, a 'k' would go to some other window."""
    rig = Rig(monkeypatch, [False], focus=False)
    state, how = music.start_in_browser("Blood")
    assert state == "silent" and "front" in how
    assert rig.keys == [] and rig.clicks == []


def test_unmeasurable_audio_is_reported_as_unconfirmed_and_nothing_is_pressed(monkeypatch):
    rig = Rig(monkeypatch, [None])
    assert music.start_in_browser("Blood") == ("unconfirmed", "")
    assert rig.keys == [] and rig.clicks == []


def test_player_click_point_is_inside_the_window():
    x, y = music._player_point((0, 0, 1920, 1080))
    assert 0 < x < 1920 and 0 < y < 1080 and x < 960               # left side, where the video is


def test_wait_for_sound_logic(monkeypatch):
    peaks = iter([0.0, 0.0, 0.2])
    monkeypatch.setattr(music, "browser_audio_peak", lambda: next(peaks))
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert music._wait_for_sound(5) is True
    monkeypatch.setattr(music, "browser_audio_peak", lambda: 0.0)
    ticks = iter(range(0, 100))
    monkeypatch.setattr("time.time", lambda: next(ticks))
    assert music._wait_for_sound(3) is False
    monkeypatch.setattr(music, "browser_audio_peak", lambda: None)
    assert music._wait_for_sound(3) is None


def test_the_real_audio_meter_does_not_crash():
    """On this PC pycaw works, elsewhere it may not: either way it returns a number or None, never raises."""
    peak = music.browser_audio_peak()
    assert peak is None or 0.0 <= peak <= 1.0
