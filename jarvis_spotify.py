"""Spotify by voice, and a playbar on his face (the owner asked). He never plays anything himself: he is only a remote control.

On this PC it goes through Windows' own media controls, with no account: play, pause, skip, back, shuffle, what's playing.
Playing on another device, playing something by name, the volume and liking a song need Spotify's Web API, once the owner has linked it:
    .venv\\Scripts\\python.exe jarvis_spotify.py --link CLIENT_ID
That opens Spotify's own page in the browser, where the owner says yes. No password comes near this program. The key it gets back is kept in
spotify.json, locked by Windows to this user of this PC. Without --link this only prints what is playing. No robot either way.

If it can't tell whether the owner wants the music on headphones or speakers, he asks, and jarvis_speaker.py switches the PC's sound over (they asked).
He doesn't ask when they said which, when they chose one or had music on here within the last hour, or when something else is already sounding, such as a game.

All by fixed rules, from what the mic heard. Song names come from outside, so they are shown and spoken but never given to Claude.
"""

import argparse
import asyncio
import base64
import ctypes
import difflib
import hashlib
import json
import re
import secrets
import socket
import sys
import threading
import time
import urllib.parse
import webbrowser
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import NamedTuple

from PIL import Image, ImageDraw

import jarvis_speaker as speaker

SAVED = Path(__file__).with_name("spotify.json")
BACK = "http://127.0.0.1:8898/callback"  # to be entered in the owner's app on developer.spotify.com exactly like this
SCOPES = "user-read-playback-state user-modify-playback-state playlist-read-private user-library-modify"
API, ACCOUNTS = "https://api.spotify.com/v1", "https://accounts.spotify.com"
PLAYING_S, IDLE_S = 10, 45  # how often to ask the Web API. It counts requests, and he works out the time in between himself
NEWS_S = 8  # out on the desk, a new song is on his face for this long. Then his eyes come back
PAUSED_S = 60  # how long a paused song stays on his face
SURE_S = 3600  # how long he takes it that the owner still wants the same speaker or headphones
ASKED_S = 40  # how long "headphones or speakers?" waits for its answer, his own talking included
LOUDER_S = 60  # this soon after he was told something about music, a bare "louder" is about the music and not his voice

LINK_FIRST = "I can only do that once Spotify is linked to me."
NOTHING = "Nothing's playing on Spotify."


class Song(NamedTuple):
    title: str
    artist: str
    playing: bool
    at: float  # seconds in, when it was looked at
    length: float
    seen: float  # time.time() then
    where: str = ""  # another device's name, or "" for this PC

    def now(self) -> float:
        at = self.at + (time.time() - self.seen if self.playing else 0)
        return min(max(0.0, at), self.length or at)


def short(title: str) -> str:
    """Without "- Remastered 2011" or "(feat. ...)", which nobody wants read out."""
    return re.sub(r"\s*[(\[](feat|ft|with|prod|remaster(ed)?)\b[^)\]]*[)\]]|\s+- .*\b(remaster(ed)?|version|edit|mono|stereo|live|mix)\b.*$", "", title, flags=re.IGNORECASE).strip() or title


class Here:
    """Spotify on this PC, through Windows' media controls."""

    def __init__(self):
        self.song, self.loop, self.manager, self.failed = None, asyncio.new_event_loop(), None, False
        self.last_on = 0.0  # time.time() when something last played here
        threading.Thread(target=self.run, daemon=True).start()

    def run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.watch())

    async def watch(self) -> None:
        try:
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager
            self.manager = await GlobalSystemMediaTransportControlsSessionManager.request_async()
        except Exception as e:  # music must never stop him
            print(f"(Spotify on this PC: {e})", flush=True)
            self.failed = True
            return
        while True:
            try:
                self.song = await self.look()
                if self.song and self.song.playing:
                    self.last_on = time.time()
            except Exception:  # Spotify was closed just then
                self.song = None
            await asyncio.sleep(1)

    def session(self):
        return next((s for s in self.manager.get_sessions() if "spotify" in s.source_app_user_model_id.lower()), None) if self.manager else None

    async def look(self) -> Song | None:
        s = self.session()
        if s is None:
            return None
        about, line = await s.try_get_media_properties_async(), s.get_timeline_properties()
        if not about.title:
            return None
        playing = int(s.get_playback_info().playback_status) == 4
        seen = line.last_updated_time.timestamp()
        if not 0 <= time.time() - seen < 7200:  # some versions leave this at the year 1601
            seen = time.time()
        return Song(short(about.title), about.artist, playing, line.position.total_seconds(), line.end_time.total_seconds(), seen)

    def tell(self, what: str, *args) -> bool:
        """Press one of its buttons: play, pause, skip_next, skip_previous, change_shuffle_active or change_playback_position."""
        async def press():
            s = self.session()
            done = bool(s and await getattr(s, f"try_{what}_async")(*args))
            await asyncio.sleep(0.15)
            self.song = await self.look()
            return done
        try:
            return asyncio.run_coroutine_threadsafe(press(), self.loop).result(4)
        except Exception as e:
            print(f"(Spotify on this PC, {what}: {e})", flush=True)
            return False


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def locked(data: bytes, open_it: bool = False) -> bytes:
    """Lock something so that only this Windows user can open it, or open it again."""
    kept, out = ctypes.create_string_buffer(data, len(data)), _Blob()
    crypt = ctypes.windll.crypt32.CryptUnprotectData if open_it else ctypes.windll.crypt32.CryptProtectData
    if not crypt(ctypes.byref(_Blob(len(data), ctypes.cast(kept, ctypes.POINTER(ctypes.c_char)))), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("Windows couldn't lock or unlock the Spotify key")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(out.data, ctypes.c_void_p))


class Trouble(Exception):
    """Something Spotify said no to, in words he can say."""


class Web:
    """Spotify's Web API, for other devices and for finding things."""

    def __init__(self):
        self.keys, self.access, self.until, self.song, self.hold = None, "", 0.0, None, 0.0
        self.lock, self.wake = threading.Lock(), threading.Event()
        self.keys = self.saved()
        if self.keys:
            threading.Thread(target=self.run, daemon=True).start()

    @staticmethod
    def saved() -> dict | None:
        try:
            kept = json.loads(SAVED.read_text(encoding="utf-8"))
            return {"client_id": kept["client_id"], "refresh": locked(base64.b64decode(kept["refresh"]), True).decode()}
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError) as e:
            print(f"(Spotify isn't linked: {e})", flush=True)
            return None

    def run(self) -> None:
        while self.keys:
            here = player.here.song if player else None
            if not (here and here.playing):  # what plays on this PC, Windows tells him for nothing
                try:
                    self.look()
                except Exception:
                    self.song = None
            self.wake.wait(PLAYING_S if self.song and self.song.playing else IDLE_S)
            self.wake.clear()

    def look(self) -> Song | None:
        got = self.ask("GET", "/me/player")
        item = (got or {}).get("item")
        where = ((got or {}).get("device") or {}).get("name") or "another device"
        self.song = Song(short(item["name"]), ", ".join(a["name"] for a in item.get("artists", [])), bool(got["is_playing"]), (got.get("progress_ms") or 0) / 1000,
                         item["duration_ms"] / 1000, time.time(), "" if where.lower() == socket.gethostname().lower() else where) if item else None
        return self.song

    def key(self) -> str:
        import requests
        with self.lock:
            if time.time() > self.until - 60:
                self.keys = self.saved() or self.keys  # another program may have been given a newer key, and then the old one stops working
                r = requests.post(f"{ACCOUNTS}/api/token", timeout=8, data={
                    "grant_type": "refresh_token", "refresh_token": self.keys["refresh"], "client_id": self.keys["client_id"]})
                if r.status_code == 400:  # it lasts 180 days, whether it's used or not
                    self.keys = None
                    raise Trouble("Spotify needs linking to me again.")
                r.raise_for_status()
                got = r.json()
                self.access, self.until = got["access_token"], time.time() + got["expires_in"]
                if got.get("refresh_token"):  # the old one stops working
                    self.keys["refresh"] = got["refresh_token"]
                    keep(self.keys["client_id"], got["refresh_token"])
            return self.access

    def ask(self, how: str, path: str, params: dict | None = None, body: dict | None = None):
        import requests
        if not self.keys:
            raise Trouble(LINK_FIRST)
        if time.time() < self.hold:
            raise Trouble("Spotify has asked me to wait a bit before I try again.")
        try:
            r = requests.request(how, API + path, params=params, json=body, timeout=8, headers={"Authorization": f"Bearer {self.key()}"})
        except requests.RequestException:
            raise Trouble("I can't reach Spotify just now.") from None
        if r.status_code == 429:
            self.hold = time.time() + min(86400, int(r.headers.get("Retry-After", 30)))
            raise Trouble("Spotify has asked me to wait a bit before I try again.")
        if r.status_code == 404 and "/player" in path:
            raise Trouble("Spotify isn't open anywhere. Open it on something first.")
        if r.status_code == 403:
            raise Trouble("Spotify won't let me do that just now.")
        if r.status_code >= 400:
            raise Trouble("Spotify couldn't do that.")
        return r.json() if r.status_code == 200 and "json" in r.headers.get("Content-Type", "") else None

    def devices(self) -> list[dict]:
        return [d for d in (self.ask("GET", "/me/player/devices") or {}).get("devices", []) if d.get("id") and not d.get("is_restricted")]

    def best(self, here: bool = False) -> dict:
        """What to play on: whatever is active, or else a computer if there is one. here: this PC if it can."""
        found = self.devices()
        if not found:
            raise Trouble("Spotify isn't open anywhere. Open it on something first.")
        return (next((d for d in found if here and this_pc(d)), None) or next((d for d in found if d["is_active"]), None)
                or next((d for d in found if d["type"] == "Computer"), found[0]))

    def start(self, body: dict | None = None, here: bool = False) -> None:
        """Play this, or carry on."""
        self.ask("PUT", "/me/player/play", {"device_id": self.best(here)["id"]}, body)


def this_pc(device: dict) -> bool:
    return (device.get("name") or "").lower() == socket.gethostname().lower()


def keep(client_id: str, refresh: str) -> None:
    SAVED.write_text(json.dumps({"client_id": client_id, "refresh": base64.b64encode(locked(refresh.encode())).decode()}), encoding="utf-8")


# What he understands. Only whole sentences: the rest goes on to the other rules and to Claude.
MUSIC = r"(the |this |that |my )?(music|song|track|tune|spotify|playlist|album|podcast)"
PAUSE = rf"(pause|stop|turn off|cut|kill)( playing)? {MUSIC}|(?P<bare>pause( it| that)?)"
PLAY = rf"(play|resume|unpause|start|continue|put on|turn on)( playing)? (some )?{MUSIC}( again| back on)?|(put|turn) (some )?{MUSIC} (back )?on|(?P<bare>resume|unpause|unpause it|keep playing)"
NEXT = rf"(play |go to )?(the )?next (song|track|tune|one)|(skip|change) {MUSIC}|(?P<bare>next|skip|skip (it|this|that|this one|that one))"
LAST = r"(play |go (back )?to )?(the )?(previous|last) (song|track|tune|one)|go back a (song|track)"
AGAIN = r"(play|start) (it|that|this|the song|that song|this song) (again|over|from the (start|beginning))|restart (the|this) (song|track)"
WHAT = (r"what('s| is) (this|that|the) (song|track|tune|music)( called)?|what('s| is) (playing|on spotify)( now| right now)?|what (song|track|tune|music) is (this|that|it|playing|on)"
        r"|who('s| is) ((this|that|it) by|(singing|playing)( this| that)?)|who (sings|made|plays) (this|that|it)( song)?|what am i listening to|name (this|that) (song|tune)")
SHUFFLE = rf"(turn |put |switch )?(on )?shuffle( {MUSIC})?( on)?|(?P<off>(turn |switch )?(off )?shuffle off|(turn|switch) off shuffle|stop shuffling|unshuffle)"
VOLUME = (rf"(turn|put) {MUSIC} (?P<way>up|down)( (a (bit|little)|a lot))?|(turn|put) (?P<way2>up|down) {MUSIC}( (a (bit|little)|a lot))?"
          rf"|{MUSIC} (?P<way3>louder|quieter)|(set |put |turn )?{MUSIC}( volume)? (to |at )?(?P<level>\d{{1,3}})( percent|%)?")
LIKE = r"(like|save|heart|add) (this|that|the) (song|track|tune)( to my (likes|liked songs|library))?|(like|save|add) (this|that|it) to my (likes|liked songs)"
MOVE = r"(play|put|move|switch|transfer) (it|this|that|the music|the song|spotify|music)( over)? (on|to|onto) (?P<device>.+)"
PUT_ON = rf"(?P<rest>.+?) (on|through|out of|over|from) {speaker.THE}{speaker.SPOT}"  # "play some jazz on my headphones"
IT_UP = rf"(turn|crank|bring|put) it (?P<up>up|down){speaker.STEP}"
LOUDER = r"((a (little )?(bit|little)|a lot|much) )?(?P<up>louder|quieter)"
QUEUE = r"(queue|queue up|add) (?P<what>.+?)( to (the|my) queue| next)?"
ASKED = r"(play|put on) (me )?(?P<what>.+?)( on spotify)?"
KINDS = {"Smartphone": ("phone", "mobile", "iphone", "android"), "Computer": ("pc", "computer", "laptop", "desktop", "here"),
         "Speaker": ("speaker", "speakers", "echo", "echo dot", "alexa"), "TV": ("tv", "telly")}
NOT_MUSIC = re.compile(r"\b(blocks?|cubes?|games?|weights|chin[- ]?ups?|with|fetch|dead|yourself|peekaboo|sneak|laps?|pyramid|stack|dance|outside|around|timer|alarm|briefing|news)\b")


def plainly(heard: str) -> str:
    text = re.sub(r"[^\w\s'%&-]", " ", heard.lower().replace("\u2019", "'"))
    text = re.sub(r"\b(hey |hi )?jarvis\b|\bplease\b|^\s*(can|could|will|would) you\b|^\s*(ok|okay|now|just)\b|\bfor me\b", " ", text)
    return " ".join(text.split())


class Player:
    def __init__(self):
        self.here, self.web, self.news, self.shown, self.stopped = Here(), None, 0.0, "", 0.0
        self.asked = None  # (when, what he was told to play), while he waits to hear which speaker
        self.chosen, self.to_here, self.talked = 0.0, False, 0.0  # when the owner last said which, whether that's for what he's doing now, and the last word about music

    def song(self) -> Song | None:
        here, there = self.here.song, self.web.song if self.web else None
        if here and here.playing or not (there and there.playing):
            return here or there
        return there

    def do(self, here: str, how: str, path: str) -> bool:
        """The same button on this PC if it's playing here, or else wherever it is playing."""
        now = self.song()
        if self.here.song and (now is None or not now.where):
            return self.here.tell(here)
        self.web.ask(how, path)
        time.sleep(0.4)
        self.web.look()
        return True

    def named(self, before: Song | None = None) -> str:
        """What's playing, once it has changed."""
        end = time.time() + 2.0
        while before and time.time() < end and (now := self.song()) and now.title == before.title:
            time.sleep(0.1)
        now = self.song()
        return f"{now.title}, by {now.artist}." if now and now.artist else f"{now.title}." if now else NOTHING

    def find(self, what: str) -> tuple[dict, str]:
        """What to play for what he was asked for, and what to say."""
        mine = re.fullmatch(r"(my |the )?(?P<a>.*?)\s*playlist\s*(called )?(?P<b>.*)", what)
        if mine and (name := (mine["a"] or mine["b"]).strip()):
            lists = {p["name"]: p["uri"] for p in (self.web.ask("GET", "/me/playlists", {"limit": 50}) or {}).get("items", []) if p}
            close = difflib.get_close_matches(name, [n.lower() for n in lists], 1, 0.6)
            if close:
                name = next(n for n in lists if n.lower() == close[0])
                return {"context_uri": lists[name]}, f"Playing your playlist {name.strip()}."
        by = re.fullmatch(r"(?P<song>.+) by (?P<artist>.+)", what)
        query = f"track:{by['song']} artist:{by['artist']}" if by else re.sub(r"^(some|a bit of|the (song|album|band)|songs by|music by|something by) ", "", what)
        got = self.web.ask("GET", "/search", {"q": query, "type": "track,artist,album", "limit": 3}) or {}
        tracks, artists, albums = ([i for i in (got.get(k) or {}).get("items", []) if i] for k in ("tracks", "artists", "albums"))
        same = lambda name: difflib.SequenceMatcher(None, name.lower(), query.lower()).ratio() > 0.85
        if not by and artists and same(artists[0]["name"]):
            return {"context_uri": artists[0]["uri"]}, f"Playing {artists[0]['name']}."
        if not by and albums and "album" in what:
            return {"context_uri": albums[0]["uri"]}, f"Playing the album {short(albums[0]['name'])}, by {albums[0]['artists'][0]['name']}."
        if not tracks:
            raise Trouble("I couldn't find that on Spotify.")
        t = tracks[0]
        return {"context_uri": t["album"]["uri"], "offset": {"uri": t["uri"]}, "track": t["uri"]}, f"Playing {short(t['name'])}, by {t['artists'][0]['name']}."

    def hear(self, heard: str) -> str | None:
        """What to say, once it's done, or None if it wasn't about music."""
        text = plainly(heard)
        if self.web and not self.web.keys and SAVED.exists():  # linked since he was started
            self.web = Web()
        try:
            said = self.sort_out(text) if text else None
        except (Trouble, speaker.NoSound) as e:
            said = str(e)
        finally:
            self.to_here = False
        if said:
            self.talked = time.time()
        return said

    def sort_out(self, text: str) -> str | None:
        """Anything about which speaker comes first, then the music itself."""
        asked, self.asked = self.asked, None
        if asked and time.time() - asked[0] < ASKED_S:
            if m := re.fullmatch(speaker.ANSWER, text):
                return self.use(m["spot"], asked[1])
            if re.fullmatch(speaker.SAME, text):
                self.chosen = time.time()
                return self.obey(asked[1])
        now = self.song()
        on = bool(now and now.playing)
        if on and (m := re.fullmatch(IT_UP, text) or time.time() - self.talked < LOUDER_S and re.fullmatch(LOUDER, text)):
            size = re.search(r"\b(a lot|much)\b", text) and " a lot" or re.search(r"\b(bit|little|touch)\b", text) and " a bit" or ""
            return self.obey(f"turn the music {'up' if m['up'] in ('up', 'louder') else 'down'}{size}")
        if m := speaker.match(speaker.USE, text) or speaker.match(speaker.WEARING, text):
            if speaker.kind(m["spot"]) != "monitor" or speaker.pick(m["spot"], speaker.outputs()):
                starts = text.startswith("play ") or re.match(r"put (the |my |some )?(music|tunes|song|spotify)\b", text)
                return self.use(m["spot"], "play the music" if starts else None, text)
        if (m := re.fullmatch(PUT_ON, text)) and (re.fullmatch(PLAY, m["rest"]) or re.fullmatch(ASKED, m["rest"])) and not NOT_MUSIC.search(m["rest"]):
            if self.web and self.web.keys or re.fullmatch(PLAY, m["rest"]):
                return self.use(m["spot"], m["rest"])
        return speaker.hear(text) or self.obey(text)

    def use(self, spot: str, then: str | None, text: str = "") -> str | None:
        """Switch the PC's sound to the headphones or the speakers, and then do what he was asked to play, if anything."""
        among = speaker.outputs()
        it = speaker.pick(spot, among)
        if it is None:  # not one of this PC's: Spotify may know a speaker of its own
            if text and self.web and self.web.keys and (found := self.known(re.sub(r"s$", "", spot))):
                return self.move_to(found)
            return speaker.missing(spot, among)
        if not it.current:
            speaker.switch(it)
        self.chosen, self.to_here = time.time(), True
        words, note, now = speaker.label(it, among), speaker.quiet_note(it, among), self.song()
        if then:
            if now and now.playing and re.fullmatch(PLAY, then):
                then = None
            else:
                return (self.obey(then) or "I couldn't play that.") + note
        if now and now.playing and now.where and re.search(r"\b(music|song|spotify|play|it)\b", text or "music"):  # it's on his phone, say, so bring it here too
            self.move_to(self.web.best(here=True))
            return f"The music's now on the {words}." + note
        return f"The sound's {'already' if it.current else 'now'} on the {words}." + note

    def unsure(self, text: str, remote: bool) -> str | None:
        """"Headphones or speakers?", if music is about to start on this PC and it isn't clear which. remote: Spotify's own account decides where it plays."""
        if self.to_here or time.time() - max(self.chosen, self.here.last_on) < SURE_S:
            return None
        try:
            among = speaker.outputs()
            if len(among) < 2 or speaker.sounding(speaker.current(among)):
                return None
        except speaker.NoSound:  # never a reason not to play
            return None
        if remote and not this_pc(self.web.best()):
            return None
        self.asked = (time.time(), text)
        return speaker.question(among)

    def obey(self, text: str) -> str | None:
        now, linked = self.song(), bool(self.web and self.web.keys)
        on = bool(now and now.playing)
        if m := re.fullmatch(PAUSE, text):
            if m["bare"] and not on:
                return None
            if not on:
                return NOTHING
            return "Paused." if self.do("pause", "PUT", "/me/player/pause") else "Spotify wouldn't pause."
        if m := re.fullmatch(PLAY, text):
            if m["bare"] and now is None:
                return None
            if on:
                return "It's already playing."
            if now is None:
                if not linked:
                    return "Spotify isn't open on this PC."
                if ask := self.unsure(text, True):
                    return ask
                self.web.start(here=self.to_here)
                self.web.wake.set()
                return "Playing."
            if now.where and self.to_here:
                self.web.start(here=True)
                self.web.wake.set()
                return "Playing."
            if not now.where and (ask := self.unsure(text, False)):
                return ask
            if not self.do("play", "PUT", "/me/player/play"):
                return "Spotify wouldn't start."
            return f"Playing {self.named()}"
        for pattern, here, path in ((NEXT, "skip_next", "/me/player/next"), (LAST, "skip_previous", "/me/player/previous")):
            if m := re.fullmatch(pattern, text):
                if now is None or m.groupdict().get("bare") and not on:
                    return None if m.groupdict().get("bare") else NOTHING
                if here == "skip_previous" and now.now() > 3:  # the first press only goes back to the start of this one
                    self.do(here, "POST", path)
                    time.sleep(0.3)
                return self.named(now) if self.do(here, "POST", path) else "Spotify wouldn't skip."
        if re.fullmatch(AGAIN, text) and now:
            done = self.here.tell("change_playback_position", 0) if not now.where else self.web.ask("PUT", "/me/player/seek", {"position_ms": 0}) is None
            return "From the start." if done else "Spotify wouldn't go back."
        if re.fullmatch(WHAT, text):
            return self.named() if on else f"It's paused. {self.named()}" if now else NOTHING
        if (m := re.fullmatch(SHUFFLE, text)) and now:
            want = not m["off"]
            done = self.here.tell("change_shuffle_active", want) if not now.where else self.web.ask("PUT", "/me/player/shuffle", {"state": str(want).lower()}) is None
            return f"Shuffle's {'on' if want else 'off'}." if done else "Spotify wouldn't change that."
        if m := re.fullmatch(VOLUME, text):
            step = speaker.step(text) * (1 if "up" in text.split() or "louder" in text else -1)
            here = bool(now and not now.where)
            if not linked and not here:
                return LINK_FIRST
            was = ((self.web.ask("GET", "/me/player") or {}).get("device") or {}).get("volume_percent") if linked else None
            if was is None or here and m["level"] is None and was >= 100 and step > 0:  # Spotify can't, or is as loud as it goes, so the PC's own volume
                if not here:
                    return "I can't change the volume on that one."
                among = speaker.outputs()
                it = speaker.current(among)
                return speaker.louder(it, among, int(m["level"]) if m["level"] else it.level + step)
            level = max(0, min(100, int(m["level"]) if m["level"] else was + step))
            self.web.ask("PUT", "/me/player/volume", {"volume_percent": level})
            return f"Music at {level} percent."
        if re.fullmatch(LIKE, text) and now:
            if not linked:
                return LINK_FIRST
            item = (self.web.ask("GET", "/me/player") or {}).get("item")
            if not item:
                return NOTHING
            self.web.ask("PUT", "/me/library", {"uris": item["uri"]})
            return f"Saved {item['name']}."
        if (m := re.fullmatch(MOVE, text)) and not NOT_MUSIC.search(text):
            named = re.sub(r"^(my|the) ", "", m["device"])
            if any(named in words for words in KINDS.values()) or re.search(r"\b(music|song|spotify)\b", text):  # "it" may be a block
                return self.move(named, text) if linked else LINK_FIRST if now else None
        if NOT_MUSIC.search(text):
            return None
        if linked and (m := re.fullmatch(QUEUE, text)) and ("queue" in text or text.endswith(" next")):
            body, said = self.find(m["what"])
            if "track" not in body:
                return "I can only queue a song."
            self.web.ask("POST", "/me/player/queue", {"uri": body["track"]})
            return said.replace("Playing", "Queued", 1)
        if m := re.fullmatch(ASKED, text):
            if not linked:
                return LINK_FIRST if "spotify" in text or " by " in text or "playlist" in text else None
            if not (now and now.playing) and (ask := self.unsure(text, True)):
                return ask
            body, said = self.find(m["what"])
            body.pop("track", None)
            self.web.start(body, self.to_here)
            self.web.wake.set()
            return said
        return None

    def known(self, asked: str) -> dict | None:
        """One of the things Spotify is open on, by its name or what sort of thing it is."""
        return next((d for d in self.web.devices() if asked in d["name"].lower() or asked in KINDS.get(d["type"], ())), None)

    def move(self, asked: str, text: str) -> str:
        best = self.known(asked)
        if best is None:
            found = self.web.devices()
            return f"I can only see {' and '.join(d['name'] for d in found)}." if found else "Spotify isn't open on anything else."
        if this_pc(best) and (ask := self.unsure(text, False)):
            return ask
        return self.move_to(best)

    def move_to(self, best: dict) -> str:
        self.web.ask("PUT", "/me/player", body={"device_ids": [best["id"]], "play": True})
        self.web.wake.set()
        return f"Moved to {'this PC' if this_pc(best) else best['name']}."

    def face(self, out: bool = False) -> Image.Image | None:
        """The playbar, if it should be on his face now. out: he's driving about, so only for a moment when the song changes."""
        now = self.song()
        if now is None:
            return None
        if now.title != self.shown:
            self.shown, self.news = now.title, time.time() if now.playing else 0.0
        self.stopped = 0.0 if now.playing else self.stopped or time.time()
        if out and time.time() - self.news > NEWS_S or self.stopped and time.time() - self.stopped > PAUSED_S:
            return None
        return playbar(now)


def pages(draw, text: str, font, room: int) -> list[str]:
    """Split a long name into parts that fit, at the spaces where it can."""
    parts, line = [], ""
    for word in text.split() or [""]:
        while draw.textlength(word, font=font) > room and len(word) > 1:  # one very long word
            cut = next(i for i in range(len(word) - 1, 0, -1) if i == 1 or draw.textlength(word[:i], font=font) <= room)
            parts += [p for p in (line, word[:cut]) if p]
            line, word = "", word[cut:]
        if line and draw.textlength(f"{line} {word}", font=font) > room:
            parts.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return parts + [line]


def playbar(song: Song, when: float | None = None) -> Image.Image:
    """The song, who it's by, and how far in it is. A long name is shown a part at a time: one picture a second is little enough not to disturb his voice."""
    from cozmo_screen import HIGH, WIDE, clock, font, halved
    when = time.time() if when is None else when
    big, creep = Image.new("L", (WIDE, HIGH)), int(when / 60) % 3 - 1  # it creeps about, to spare the screen
    draw = ImageDraw.Draw(big)
    for words, sizes, y in ((song.title, (24, 20, 17, 15), 0), (song.artist if not song.where else f"{song.artist} · {song.where}", (15, 13), 27)):
        size = next((s for s in sizes if draw.textlength(words, font=font(s)) <= WIDE - 4), sizes[-1])
        shown = pages(draw, words, font(size), WIDE - 4)
        part = shown[int(when / 3) % len(shown)]
        draw.text(((WIDE - draw.textlength(part, font=font(size))) / 2 + creep, y + (sizes[0] - size) // 2), part, font=font(size), fill=255)
    if song.playing:
        draw.polygon([(3, 49), (3, 61), (12, 55)], fill=255)
    else:
        draw.rectangle((3, 49, 6, 61), fill=255)
        draw.rectangle((9, 49, 12, 61), fill=255)
    at = clock(song.now())
    end = WIDE - 6 - round(draw.textlength(at, font=font(14)))
    draw.text((end + 4, 47), at, font=font(14), fill=255)
    draw.rectangle((17, 50, end - 2, 60), outline=255)
    full = round((end - 23) * min(1.0, song.now() / song.length)) if song.length else 0
    if full > 0:
        draw.rectangle((19, 53, 19 + full, 58), fill=255)
    return halved(big)


player = None


def ready() -> Player:
    """Started the first time something asks, never by importing this."""
    global player
    if player is None:
        player = Player()
        player.web = Web()
    return player


def hear(heard: str) -> str | None:
    return ready().hear(heard)


def face(out: bool = False) -> Image.Image | None:
    return ready().face(out)


def link(client_id: str) -> int:
    """Ask Spotify, in the owner's browser, whether he may. PKCE, so there is no client secret to keep."""
    import requests
    proof, state, got = secrets.token_urlsafe(64), secrets.token_urlsafe(16), {}

    class Answer(BaseHTTPRequestHandler):
        def do_GET(self):
            asked = urllib.parse.urlparse(self.path)
            said = {k: v[0] for k, v in urllib.parse.parse_qs(asked.query).items()}
            ours = asked.path == "/callback" and said.get("state") == state
            if ours:
                got.update(said)
            self.send_response(200 if ours else 404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this." if ours and "code" in said else b"That didn't work." if ours else b"")

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 8898), Answer)
    server.timeout = 5
    webbrowser.open(f"{ACCOUNTS}/authorize?" + urllib.parse.urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": BACK, "scope": SCOPES, "state": state, "code_challenge_method": "S256",
        "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(proof.encode()).digest()).rstrip(b"=").decode()}))
    print("Spotify's page is open in your browser. Press Agree there.", flush=True)
    end = time.monotonic() + 300
    while not got and time.monotonic() < end:
        server.handle_request()
    server.server_close()
    if "code" not in got:
        print(f"Not linked: {got.get('error', 'no answer after 5 minutes')}")
        return 1
    r = requests.post(f"{ACCOUNTS}/api/token", timeout=10, data={
        "grant_type": "authorization_code", "code": got["code"], "redirect_uri": BACK, "client_id": client_id, "code_verifier": proof})
    if r.status_code != 200:
        print(f"Not linked: Spotify answered {r.status_code}")
        return 1
    keep(client_id, r.json()["refresh_token"])
    print("Linked.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="What's playing on Spotify. No robot.")
    parser.add_argument("--link", metavar="CLIENT_ID", help="link the owner's Spotify, for other devices and for playing things by name")
    args = parser.parse_args()
    if args.link:
        return link(args.link)
    ready()
    time.sleep(2)
    print(player.named(), "Linked." if player.web.keys else "Not linked, so only this PC.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
