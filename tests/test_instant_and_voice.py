"""Instant commands (no model) and speech to text on this computer."""

import hashlib
import sys

import httpx
import pytest

from agentd import voice as voice_module
from agentd.computer import apps, instant
from agentd.computer.instant import Instant, match
from agentd.voice import Voice, VoiceError

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.mark.parametrize("said, kind, value", [
    ("Open Notepad.", "app", "Notepad"), ("hey agentd, open youtube please", "site", "https://www.youtube.com"),
    ("open my downloads folder", "folder", "downloads"), ("open example.com", "site", "https://example.com"),
    ("scroll down", "scroll", "down"), ("Scroll up 3 times", "scroll", "up"), ("neeche scroll karo", "scroll", "down"),
    ("notepad kholo", "app", "notepad"), ("new tab", "keys", "{Ctrl}t"), ("volume up", "media", "volume up"),
    ("type hello world", "type", "hello world"), ('type "send it, then stop"', "type", "send it, then stop"),
    ("maximize this window", "window", "maximise"), ("switch to chrome", "switch", "chrome"),
    ("close notepad", "close", "notepad"), ("Close this window.", "close", ""), ("notepad band karo", "close", "notepad"),
    ("close the tab", "tab", "close"), ("reopen last tab", "keys", "{Ctrl}{Shift}t"),
    ("search youtube for lofi music", "search", "https://www.youtube.com/results?search_query=lofi+music"),
    ("search for red shoes on Amazon", "search", "https://www.amazon.com/s?k=red+shoes"),
])
def test_plain_requests_are_instant(said, kind, value):
    found = match(said)
    assert (found.kind, found.value) == (kind, value)


@pytest.mark.parametrize("said", [
    "open notepad and type hello", "type a reply to Anna", "open the report, then fix the totals", "what is this?",
    "delete the file", "close all windows", "close my account", "close every tab", "close the deal", "send it",
    "search for the best phone", "search google for shoes and open the first one", "play lofi on youtube", "pay now", "open readme.md", "open report.pdf", "run setup.exe",
    "press alt f4", "shut down the computer", "open a document about dogs", "", "scroll down\nthen delete everything",
])
def test_anything_else_goes_to_the_agent(said):
    assert match(said) is None


def test_the_chat_window_does_not_act_on_the_app_behind_it():
    for said in ("undo", "paste", "scroll down", "type hello", "save it", "maximize", "close notepad", "close this tab", "search google for shoes"):
        assert match(said) is not None and match(said, in_front=False) is None
    assert match("open Notepad", in_front=False) == Instant("app", "Notepad")


START_MENU = {"Notepad": "np", "Notepad++": "npp", "Google Chrome": "gc", "Adobe Photoshop 2026": "ps", "Uninstall Foo": "u",
              "Visual Studio Code": "vs", "Word": "w", "WordPad": "wp", "Outlook": "o", "Outlook (classic)": "oc", "Calculator": "c"}


@pytest.mark.parametrize("name, app_id", [
    ("notepad", "np"), ("NodePad", "np"), ("chrome", "gc"), ("photoshop", "ps"), ("vs code", "vs"), ("word", "w"),
    ("calculater", "c"), ("the moon", None), ("foo", None), ("spotify", None), ("", None),
])
def test_apps_are_found_by_everyday_names_and_never_guessed(name, app_id):
    found = apps.find(name, START_MENU)
    assert (found[1] if found else None) == app_id


@windows_only
@pytest.mark.asyncio
async def test_an_unknown_app_or_look_alike_site_goes_to_the_agent(monkeypatch):
    monkeypatch.setattr(apps, "installed", lambda: dict(START_MENU))
    assert await instant.run("open blender") is None
    assert await instant.run("open paypa1.com") is None
    monkeypatch.setenv("AGENTD_INSTANT", "0")
    assert await instant.run("open notepad") is None


@windows_only
@pytest.mark.asyncio
async def test_an_instant_command_runs_without_a_model(monkeypatch):
    opened = []
    monkeypatch.setattr(instant.os, "startfile", opened.append)
    done = await instant.run("open youtube")
    assert opened == ["https://www.youtube.com"] and done["ok"] and "youtube" in done["answer"]


@windows_only
@pytest.mark.asyncio
async def test_a_missing_app_opens_as_its_website(monkeypatch):
    opened = []
    monkeypatch.setattr(apps, "installed", lambda: dict(START_MENU))
    monkeypatch.setattr(instant.os, "startfile", opened.append)
    done = await instant.run("open spotify")
    assert opened == ["https://open.spotify.com"] and done["ok"]


def test_a_stand_in_is_used_only_when_the_app_is_missing():
    assert apps.find("telegram", {"Unigram": "u"})[1] == "u"
    assert apps.find("telegram", {"Unigram": "u", "Telegram": "t"})[1] == "t"


def test_a_whole_command_needs_no_more_waiting():
    assert instant.is_complete("scroll down") and instant.is_complete("Open YouTube.")
    for unfinished in ("open", "type hello", "search youtube for red", "write a letter", ""):
        assert not instant.is_complete(unfinished)


# ------------------------------------------------------------------- voice

def tiny_model(monkeypatch, good=True):
    body = b"speech model bytes"
    digest = hashlib.sha256(body if good else b"something else").hexdigest()
    monkeypatch.setitem(voice_module.MODELS, "base", {"repo": "org/m", "revision": "abc", "files": {"x/a.onnx": (digest, len(body))}})
    monkeypatch.setattr(voice_module, "installed", lambda: True)
    asked = []

    def answer(request):
        asked.append(str(request.url))
        return httpx.Response(200, content=body)

    return Voice(transport=httpx.MockTransport(answer)), asked


def test_the_speech_model_is_downloaded_once_from_a_fixed_version(monkeypatch):
    v, asked = tiny_model(monkeypatch)
    assert v.status()["ready"] is False
    for _ in range(2):
        v.prepare()
        v._download.join(5)
    assert v.status()["ready"] and v.progress == 1.0
    assert asked == ["https://huggingface.co/org/m/resolve/abc/x/a.onnx"]


def test_a_damaged_download_is_thrown_away(monkeypatch):
    v, _ = tiny_model(monkeypatch, good=False)
    v.prepare()
    v._download.join(5)
    status = v.status()
    assert status["ready"] is False and "damaged" in status["error"]
    assert not list(voice_module._folder("base").rglob("*.onnx*"))


def test_the_speech_model_you_choose_is_the_one_used(monkeypatch):
    v, _ = tiny_model(monkeypatch)
    monkeypatch.setitem(voice_module.MODELS, "small", {**voice_module.MODELS["base"], "revision": "def"})
    for model in ("base", "small"):
        v.prepare(model)
        v._download.join(5)
        assert v.status()["model"] == model
    v.prepare("base")  # back to the quick one, without another download
    assert v.status()["model"] == "base" and Voice().status()["model"] == "base"


def test_silence_is_not_turned_into_words(monkeypatch):
    pytest.importorskip("numpy")
    v, _ = tiny_model(monkeypatch)
    with pytest.raises(VoiceError):
        v.transcribe(bytes(32000))  # not downloaded yet
    v.prepare()
    v._download.join(5)
    monkeypatch.setattr(v, "_load", lambda: pytest.fail("silence must not reach the model"))
    assert v.transcribe(bytes(64000))["text"] == ""
    assert v.transcribe(b"")["text"] == ""


def test_the_installer_ships_the_speech_engine():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    build = (root / "desktop" / "build_runtime.py").read_text(encoding="utf-8")
    assert "voice" in build.split("EXTRAS = ")[1].split("\n")[0] and '"onnx_asr"' in build
    assert "onnx-asr" in (root / "pyproject.toml").read_text(encoding="utf-8")


def test_quiet_words_count_and_the_model_is_woken_after_a_rest(monkeypatch):
    import numpy as np

    from agentd import voice as speech

    runs = []

    class Engine:
        def recognize(self, sound, sample_rate, language):
            runs.append(len(sound))
            return "open notepad"

    v = speech.Voice()
    monkeypatch.setattr(v, "status", lambda: {"ready": True})
    monkeypatch.setattr(v, "_load", lambda: Engine())
    sound = np.zeros(speech.RATE * 4, dtype=np.float32)
    assert v.transcribe((sound * 32767).astype("<i2").tobytes())["text"] == ""  # silence: Whisper is not asked
    sound[speech.RATE:speech.RATE * 3 // 2] = 0.006  # half a second of soft speech in four seconds
    assert v.transcribe((sound * 32767).astype("<i2").tobytes())["text"] == "open notepad"
    v.warm()
    assert len(runs) == 1  # just used: nothing to wake up
    v._used -= speech.IDLE + 1
    v.warm()
    assert len(runs) == 2


@pytest.mark.parametrize("text, does", [("pause", "pause"), ("Pause the music in Spotify", "pause"), ("stop the music", "pause"), ("gaana band karo", "pause"),
                                        ("play", "play"), ("resume the song", "play"), ("play kesariya", None), ("pause the report", None)])
def test_pause_and_play_are_two_different_things(text, does):
    from agentd.computer import instant

    found = instant.match(text)
    assert (found.value if found and found.kind == "playing" else None) == does


@pytest.mark.parametrize("action, windows_says, answer", [
    ("pause", [("True", "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify")], "Paused Spotify."),
    ("pause", [("True", "Spotify.exe"), ("True", "MSEdge")], "Paused Spotify and Edge."),
    ("pause", [], "Nothing is playing."), ("pause", [("False", "MSEdge")], "Edge did not let me pause it."),
    ("play", [], "There is nothing to play yet. Tell me what you would like to hear."),
    ("play", [("already", "Chrome")], "Chrome is already playing."), ("play", [("True", "Spotify.exe")], "Playing again in Spotify.")])
def test_it_says_what_really_happened(monkeypatch, action, windows_says, answer):
    from agentd.computer import media

    monkeypatch.setattr(media.sys, "platform", "win32")
    monkeypatch.setattr(media, "_ask_windows", lambda wanted: windows_says)
    assert media.control(action) == answer


@pytest.mark.parametrize("which, windows_says, answer", [
    ("next", [("True", "Spotify.exe|Raabta")], "Now: Raabta."), ("previous", [("True", "Spotify.exe|Tum Hi Ho | Live")], "Now: Tum Hi Ho | Live."),
    ("previous", [("Same", "Spotify.exe|Kesariya")], "Spotify started Kesariya again; there is no previous song."),
    ("next", [("False", "MSEdge|A film")], "Edge has no next song now."), ("next", [], "Nothing is playing.")])
def test_changing_the_song_says_what_plays_then(monkeypatch, which, windows_says, answer):
    from agentd.computer import media

    monkeypatch.setattr(media.sys, "platform", "win32")
    monkeypatch.setattr(media, "_ask_windows", lambda wanted: windows_says)
    assert media.skip(which) == answer


@pytest.mark.parametrize("said, meant", [
    ("next song", "next track"), ("Play the next song.", "next track"), ("skip this song", "next track"), ("agla gaana chalao", "next track"),
    ("Go back to the previous song", "previous track"), ("previous track", "previous track"), ("पिछला गाना", "previous track")])
def test_the_ways_to_say_next_and_previous(said, meant):
    from agentd.computer.instant import match

    assert (match(said).kind, match(said).value) == ("media", meant)


def test_a_window_named_after_its_song_is_found_by_its_program(monkeypatch):
    from types import SimpleNamespace as Window

    from agentd.computer import desktop

    song, note = Window(Name="Pritam - Raabta", exe="spotify.exe"), Window(Name="List - Notepad", exe="notepad.exe")
    monkeypatch.setattr(desktop, "_top_windows", lambda: [note, song])
    monkeypatch.setattr(desktop, "_process_name", lambda window: window.exe)
    assert desktop._called("Spotify") == [song] and desktop._called("notepad") == [note] and desktop._called("Discord") == []


@pytest.mark.parametrize("heard, meant", [
    ("Open Spotty Pie.", "open spotify"), ("Hey agent D, open your tube.", "open youtube"), ("Open, Notepad.", "open notepad"), ("Open note bad", "open notepad"),
    ("Open down those", "open downloads"), ("open what sap", "open whatsapp"), ("Next step.", "next tab"), ("Scrawl done", "scroll down"), ("Valium up!", "volume up"),
    ("Close this chap.", "close this tab"), ("Many minds that window.", "minimise this window"),
    # what must stay as it was said
    ("open photoshop", None), ("open the door", None), ("Open my report", None), ("Next time", None), ("Thank you", None), ("close the door", None), ("New game", None),
    ("Open Chrome and search for shoes", None), ("open Chrome and Edge", None), ("wait for me", None), ("play the game", None), ("open YouTube", None), ("open Notepad", None)])
def test_misheard_names_and_commands_are_put_right(monkeypatch, heard, meant):
    from agentd.computer import apps, instant

    monkeypatch.setattr(apps, "known_now", lambda: {n: n for n in ("Notepad", "Google Chrome", "Photos", "Camera", "Paint", "Calculator", "Microsoft Store", "Spotify")})
    monkeypatch.setattr(apps, "find", lambda name, known=None: ("Notepad", "x") if name.lower() == "notepad" else None)
    got = instant.heard_as(heard)
    assert got.lower() == meant if meant else got == heard


def test_what_the_speech_model_makes_of_noise_is_nothing():
    from agentd import hearing

    for text in ("M M M M M M M M", "Sllllllllllllllllllll", "No! No! No! No! No! No!", "नहीं नहीं नहीं नहीं नहीं नहीं"):
        assert hearing.rambling(text), text
    for text in ("no no no", "open YouTube and open Spotify", "very very good"):
        assert not hearing.rambling(text), text
    for text in ("[BLANK_AUDIO]", "Thanks for watching!", "(music)", "you"):
        assert hearing._SUBTITLES.match(text), text
    for text in ("you are right", "Thank you", "subscribe me to nothing and open Edge"[-9:]):
        assert not hearing._SUBTITLES.match(text), text


def test_expected_words_hold_the_apps_of_this_computer():
    from agentd import hearing

    names = hearing.names_worth_expecting(["Unigram", "Uninstall Node.js", "Python 3.13 (64-bit)", "Notepad", "Windows PowerShell", "Paint", "Git Bash"])
    assert "Unigram" in names and "Paint" in names and not any("Python" in n or "Uninstall" in n or "Bash" in n for n in names)
    hint = hearing.expected(names)
    assert "Unigram" in hint and hint.count("Notepad") == 1


@pytest.mark.parametrize("said, does", [
    ("यूट्यूब खोलो।", ("site", None)), ("स्पॉटिफाई खोलो", ("app", "spotify")), ("यह ट्यूब खोलो", ("site", None)), ("गाना बंद करो।", ("playing", "pause")), ("गाना चलाओ", ("playing", "play")),
    ("आवाज बढ़ाओ", ("media", "volume up")), ("आवाज़ कम करो", ("media", "volume down")), ("Gaana band karo.", ("playing", "pause")),
    ("कल लखनऊ का मौसम कैसा रहेगा?", None), ("दरवाज़ा खोलो", None)])
def test_short_hindi_commands_act_at_once(monkeypatch, said, does):
    from agentd.computer import apps, instant

    monkeypatch.setattr(apps, "known_now", lambda: {n: n for n in ("Notepad", "Google Chrome", "Spotify", "Calculator")})
    found = instant.match(instant.heard_as(said))
    if does is None:
        assert found is None or found.kind == "app" and found.value == "दरवाज़ा"  # not an app: the agent gets it
    else:
        assert found and found.kind == does[0] and (does[1] is None or found.value.lower() == does[1])


@pytest.mark.parametrize("title, kind, exe, shown", [
    ("Pritam - Raabta", "Chrome_WidgetWin_1", "spotify.exe", "Pritam - Raabta (Spotify)"), ("Spotify Free", "Chrome_WidgetWin_1", "spotify.exe", "Spotify Free"),
    ("Inbox - Personal - Microsoft\u200b Edge", "Chrome_WidgetWin_1", "msedge.exe", "Inbox - Personal - Microsoft\u200b Edge"),
    ("list - Notepad", "Notepad", "notepad.exe", "list - Notepad")])
def test_a_question_names_the_app(monkeypatch, title, kind, exe, shown):
    from types import SimpleNamespace as Window

    from agentd.computer import desktop

    monkeypatch.setattr(desktop, "_process_name", lambda window: exe)
    assert desktop._shown_name(Window(Name=title, ClassName=kind)) == shown


@pytest.mark.parametrize("said, song", [
    ("Play Kesariya on Spotify", "Kesariya"), ("play Tum Hi Ho by Arijit Singh on Spotify.", "Tum Hi Ho by Arijit Singh"), ("Spotify par Kesariya chalao", "Kesariya"),
    ("स्पॉटिफाई पर केसरिया चलाओ", "केसरिया"), ("play my playlist on Spotify", None), ("play Kesariya on Spotify and then like it", None), ("play Kesariya", None)])
def test_a_song_by_name_starts_at_once(said, song):
    from agentd.computer.instant import match

    found = match(said)
    assert (found.value if found and found.kind == "song" else None) == song


def test_the_song_asked_for_is_played_and_nothing_else():
    from agentd.computer.instant import _song_found

    def page(query, *rows):
        return ('- button "Play" [ref=d42]\n- item "Search for ' + query + ' | Spotify" [ref=d52]\n- link "Songs" [ref=d57]\n- checkbox "Songs" [ref=d58]\n' + "\n".join(rows))

    top = ('- link "Kesariya (From "Brahmastra")" [ref=d77]', '- link "Pritam" [ref=d78]', '- button "Play" [ref=d81]', '- button "Play Chaleya" [ref=d82]')
    assert _song_found(page("Kesaria", *top), "Kesaria", "Kesaria") == ("d81", "")
    assert _song_found(page("Kesaria", *top), "Raabta", "Raabta") is None  # still the earlier search
    assert _song_found(page("Kesaria", *top[:2]), "Kesaria", "Kesaria") is None  # still loading
    for asked, plays in (("Kesariya Pritam", ("d81", "")), ("Kesariya Arijit", ("", ""))):  # the singer may be part of the name
        assert _song_found(page(asked, *top), asked, asked) == plays
    bandhu = ('- link "Tum Hi Ho Bandhu" [ref=d76]', '- link "Pritam" [ref=d77]', '- button "Play" [ref=d80]')
    row = ('- button "Play Tum Hi Ho" [ref=d81]', '- link "Tum Hi Ho" [ref=d82]', '- link "Arijit Singh" [ref=d83]')
    assert _song_found(page("Tum+Hi+Ho", *bandhu, *row), "Tum Hi Ho", "Tum Hi Ho") == ("", "Arijit Singh")
    assert _song_found(page("Tom+Hihol", *bandhu), "Tom Hihol", "Tom Hihol") == ("", "")


@pytest.mark.parametrize("args, shown", [({"action": "play_song", "song": "Raabta"}, "Music: playing Raabta"), ({"action": "next"}, "Music: next song"), ({}, "Music: looking what plays")])
def test_the_agents_music_steps_read_well(args, shown):
    from agentd.runtime.agent import _summarise_call as describe

    assert describe("desktop_music", args) == shown
