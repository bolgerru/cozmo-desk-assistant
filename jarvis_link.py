"""Lets the owner's phone app see through his camera and move him (owner asked). Part of cozmo_alive.py, not a script.

It listens on this PC only, and only jarvis_app.py talks to it, which lets in nobody but the owner. Two rules:
- Pictures: the newest one is kept in memory and never written to disk. Nothing is taken in unless somebody is watching, and then his back lights are red,
  so whoever is in the room can tell.
- Moves: buttons, taps and orders the owner types in the app ("this should be possible"), never anything from an email, a message or a web page.
  Typed ones are read by the same separate Claude as spoken ones (jarvis_orders.py), which has no tools and sees only those words and where he is. All pass
  the same check() and are driven by the same moves, inside the fence, with every stop on. The newest order replaces the one before, and one he couldn't start within ORDER_S is dropped.
"""

import io
import json
import math
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np
import pycozmo
from pycozmo import lights

from jarvis_orders import Interpreter, check

PORT = 47554
MAY_MOVE = True  # moves from the app. Passed on the pretend desk: 13 runs with app moves, then the usual six
WATCH_S = 4.0  # nobody has asked for a picture for this long, so nobody is watching
ORDER_S = 30.0
ORDERED_S = 20.0  # just told to move, he does that instead of also saying so
SAY_S = 45.0  # an answer from the app is worth saying for this long
SAY_MOST = 320  # letters. The rest is there to read
AGAIN_S = 1.5  # no pictures for this long while somebody watches, so his camera needs switching on again
LIGHT_S = 3.0
REFUSED = "No room", "He can't find a way", "Battery low"  # how the lines start that say a move isn't going to happen
TILT_S = 2.0  # after that he has moved on
SHORT = {"home": "home", "out": "out", "stay": "stay", "look": "keep_looking", "carry on": "carry_on"}  # find_order() in cozmo_alive.py
LOWEST, HIGHEST = -20, 42  # degrees, for his head


def aloud(text: str) -> str:
    """An answer written for reading, as something short enough to listen to."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", re.sub(r"[*_`#>|]+", "", text))
    lines = [re.sub(r"^\s*(?:[-•]|\d+[.)])\s+", "", line).strip() for line in text.splitlines()]
    text = " ".join(line if line[-1] in ".!?:,;" else line + "." for line in lines if line)
    if len(text) <= SAY_MOST:
        return text
    said = ""
    for part in re.split(r"(?<=[.!?])\s+", text):
        if len(said) + len(part) > SAY_MOST:
            break
        said += part + " "
    return (said or text[:SAY_MOST].rsplit(" ", 1)[0] + "... ") + "The rest is in the app."


class Link:
    def __init__(self):
        self.lock, self.fresh = threading.Lock(), threading.Condition()
        self.image, self.count, self.seen = None, 0, 0.0
        self.until = 0.0  # somebody is watching until then
        self.cli, self.on, self.asked, self.lit, self.tilted = None, False, 0.0, 0.0, False
        self.order, self.tilt = None, None  # (when, plan), (when, degrees)
        self.mine = False  # whether what he's doing was asked for in the app
        self.said = ""  # what came of the last order
        self.words, self.ordered = None, -1e9  # an answer to say aloud: (when, text), and when he was last told to move
        self.asleep = False  # his eyes are shut on his charger, at night or in the dark: then he says no answers from the app either
        self.near = lambda: False  # cozmo_alive.py: whether the owner is in the room
        self.last = {}  # what he knew of the desk when he was last out
        self.face = None  # when he last saw a face, cm out and cm right. Kept in memory only, and only the last one
        self.desk = {}  # where the edges and the monitor are, for the app's map
        self.state = dict  # cozmo_alive.py: how he is, for the app
        self.resting = lambda: False
        self.short, self.place, self.claude = lambda text: None, lambda: "", ""  # cozmo_alive.py: its fixed orders, where he is, and which Claude to run
        self.own, self.kept, self.drop = lambda text: None, dict, lambda kind, at: False  # cozmo_alive.py: his alarms, timers, focus and quiet time by fixed rules
        self.ai = Interpreter()  # its own, as his ears may be using theirs

    # His camera.
    def attach(self, cli) -> None:
        self.cli, self.image, self.on, self.lit, self.tilted = cli, None, False, 0.0, False
        cli.add_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)

    def watched(self) -> bool:
        return time.monotonic() < self.until

    def on_image(self, cli, image) -> None:
        now = time.monotonic()
        if cli is not self.cli:
            return
        if not self.watched():
            self.image = None
            if self.lit:
                self.lit = 0.0
                cli.set_backpack_lights_off()
            return
        if now - self.lit > LIGHT_S:
            self.lit = now
            cli.set_all_backpack_lights(lights.red_light)
        with self.fresh:
            self.image, self.count, self.seen = image, self.count + 1, now
            self.fresh.notify_all()

    def keep(self, cli) -> None:
        """Parked, where his camera is off: on while somebody watches. Out on the desk it is on anyway."""
        now = time.monotonic()
        if self.watched():
            if now - max(self.seen, self.asked) > AGAIN_S:
                self.asked, self.on = now, True
                cli.enable_camera(color=True)
            self.nod(cli)
        elif self.on:
            self.pause(cli)
            if self.tilted:
                self.tilted = False
                cli.set_head_angle(0.0, max_speed=2.0)

    def nod(self, cli) -> None:
        """Look up or down as asked. Only called while he stands still: driving, he needs his head level."""
        tilt, self.tilt = self.tilt, None
        if tilt and time.monotonic() - tilt[0] < TILT_S:
            self.tilted = True
            cli.set_head_angle(math.radians(tilt[1]), max_speed=2.0)

    def pause(self, cli) -> None:
        """Before he speaks: the Wi-Fi is needed for his voice."""
        if self.on:
            self.on, self.image = False, None
            cli.enable_camera(False)
        if self.lit:
            self.lit = 0.0
            cli.set_backpack_lights_off()

    def picture(self, after: int, wait: float = 1.0) -> tuple[int, bytes] | None:
        """The newest picture as a JPEG, once there is one newer than number `after`."""
        from cozmo_marker import scrambled
        self.until = time.monotonic() + WATCH_S
        end = time.monotonic() + wait
        while True:
            with self.fresh:
                while self.image is None or self.count == after:
                    if not self.fresh.wait(max(0.0, end - time.monotonic())):
                        return None
                image, count = self.image, self.count
            if not scrambled(np.asarray(image.convert("L"))):
                break
            after = count  # so on to the next one
        out = io.BytesIO()
        image.convert("RGB").resize((320, 240)).save(out, "JPEG", quality=70)
        return count, out.getvalue()

    # Moving him.
    def ask(self, moves, anyway: bool) -> dict:
        if not MAY_MOVE:
            return {"error": "Moving him from here isn't switched on yet. It has to pass on the pretend desk first."}
        plan = check(json.dumps({"moves": moves, "say": ""})) if isinstance(moves, list) and moves else None
        if not plan or not plan["moves"] or len(plan["moves"]) != len(moves):
            return {"error": "He doesn't know that move."}
        if self.resting() and not anyway:
            return {"resting": True, "error": "He has been told to be quiet, and his motors are loud."}
        with self.lock:
            self.order, self.said, self.ordered = (time.monotonic(), plan), "", time.monotonic()
        return {"ok": True}

    def typed(self, text: str) -> dict:
        """What the owner typed in the app. {"order": False} if it isn't one, or else what to answer."""
        if done := self.own(text):  # "wake me at half ten", "stay quiet for an hour": no Claude for these, as when they're said aloud
            return {"order": True, "say": done}
        short = self.short(text)
        plan = {"moves": [{"do": SHORT[short]}], "say": "Okay."} if short in SHORT else self.ai.plan(self.claude, text, self.place())
        if plan is None:
            return {"order": False}
        if not plan["moves"]:
            return {"order": True, "say": plan["say"]}
        where = self.about().get("where")
        if where == "lost":
            return {"order": True, "say": "He has to be put back on his charger by hand first."}
        if where == "home" and all(m["do"] in ("home", "stay", "keep_looking") for m in plan["moves"]):
            return {"order": True, "say": "He's already on his charger."}
        got = self.ask(plan["moves"], bool(re.search(r"\banyway\b", text, re.IGNORECASE)))
        if got.get("resting"):
            return {"order": True, "say": 'He has been told to be quiet, and his motors are loud. To move him all the same, type it again with "anyway".'}
        return {"order": True, "say": got.get("error") or plan["say"] + (" He's on his charger, so he drives off it first." if where == "home" else "")}

    # What is answered in the app, he says too, but only with the owner in the room (owner asked).
    def tell(self, text: str) -> bool:
        """An answer the app has just given. False if he won't say it: nobody there, told to be quiet, or already busy doing what was asked."""
        text = aloud(text)
        if not text or self.resting() or not self.near() or time.monotonic() - self.ordered < ORDERED_S:
            return False
        with self.lock:
            self.words = time.monotonic(), text
        return True

    def to_say(self) -> str | None:
        """What to say now, once. Late, it's dropped: they have read it by then."""
        with self.lock:
            words, self.words = self.words, None
        return words[1] if words and time.monotonic() - words[0] < SAY_S and not self.resting() and self.near() else None

    def silent(self) -> bool:
        """Whether to do what the app asked without a sound, as whoever asked isn't there to hear it."""
        return self.mine and not self.near()

    def waiting(self) -> bool:
        with self.lock:
            if self.order and time.monotonic() - self.order[0] > ORDER_S:
                self.order, self.said = None, "He couldn't get to that in time, so it was dropped."
            return self.order is not None

    def give(self, orders) -> None:
        """Hand the waiting order over, as if it had been spoken."""
        with self.lock:
            order, self.order = self.order, None
        if order:
            print("Order from the app.", flush=True)
            self.mine = True
            self.said = orders.take({"moves": order[1]["moves"], "say": ""})

    def listen_to(self, desk) -> None:
        """So that whoever tapped is told when he can't: he prints it, but stands there without a word."""
        say = desk.say

        def heard(text: str) -> None:
            if self.mine and text.startswith(REFUSED):
                self.said = text
            say(text)

        desk.say = heard

    def back(self, state) -> None:
        """An outing is over: keep what he knew of the desk, for the map. Mustn't fail, as his motors and camera are being switched off."""
        try:
            self.last = self.state()
        except Exception as e:
            print(f"(no map kept: {type(e).__name__})", flush=True)
        self.state = state

    def about(self) -> dict:
        try:
            how = self.state()
        except Exception as e:  # half way through a change. The app asks again in a second
            how = {"trouble": type(e).__name__}
        try:
            kept = self.kept()
        except Exception as e:
            kept = {"trouble": type(e).__name__}
        return {**how, "own": kept, "desk": self.desk, "waiting": self.waiting(), "said": self.said, "resting": bool(self.resting()), "moves": MAY_MOVE}


link = Link()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_) -> None:
        pass

    def reply(self, code: int, body: bytes = b"", kind: str = "application/json", **more) -> None:
        self.send_response(code)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), **more}.items():
            self.send_header(name, value)
        try:
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:  # whoever asked has gone, such as a closed camera view
            self.close_connection = True

    def mine(self) -> bool:
        """Only jarvis_app.py. A web page open on this PC can't send that header."""
        return self.headers.get("X-Jarvis") == "1" and (self.headers.get("Host") or "").split(":")[0] == "127.0.0.1"

    def do_GET(self) -> None:
        url = urlparse(self.path)
        if not self.mine():
            return self.reply(403)
        if url.path == "/state":
            return self.reply(200, json.dumps(link.about(), default=float).encode())
        if url.path == "/eyes":
            try:
                got = link.picture(int(parse_qs(url.query).get("after", ["0"])[0]))
            except ValueError:
                return self.reply(400)
            return self.reply(200, got[1], "image/jpeg", **{"X-Count": str(got[0])}) if got else self.reply(204)
        self.reply(404)

    def do_POST(self) -> None:
        if not self.mine():
            return self.reply(403)
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size < 4000:
                raise ValueError
            got = json.loads(self.rfile.read(size))
            if self.path == "/move":
                return self.reply(200, json.dumps(link.ask(got["moves"], got.get("anyway") is True)).encode())
            if self.path == "/say":
                return self.reply(200, json.dumps(link.typed(str(got["text"])[:300])).encode())
            if self.path == "/tell":
                return self.reply(200, json.dumps({"ok": link.tell(str(got["text"]))}).encode())
            if self.path == "/drop":  # one of his timers, alarms or reminders for a moment
                return self.reply(200, json.dumps({"ok": bool(link.drop(str(got["kind"]), float(got["at"])))}).encode())
            if self.path == "/tilt":
                link.tilt = time.monotonic(), max(LOWEST, min(HIGHEST, float(got["degrees"])))
                return self.reply(200, b'{"ok": true}')
        except (AttributeError, KeyError, TypeError, ValueError):
            return self.reply(400)
        self.reply(404)


class Server(ThreadingHTTPServer):
    daemon_threads, allow_reuse_address = True, False


def start() -> None:
    """Never stops him working: without it he only can't be seen or moved from the app."""
    try:
        threading.Thread(target=Server(("127.0.0.1", PORT), Handler).serve_forever, daemon=True).start()
    except OSError as e:
        print(f"(the phone app can't reach him: {e})", flush=True)
