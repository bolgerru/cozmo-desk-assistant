"""Jarvis, out and about: he wanders his part of the desk with a bit of character, stops to talk when he hears
"Hey Jarvis", and parks himself on his charger when his battery runs low. Then he keeps listening from there.

Run:  .venv\\Scripts\\python.exe cozmo_alive.py --watching [--minutes 20] [--quiet]
Keys: H sends him home, Ctrl+C stops him where he is. Once he is home, Enter sends him out again and Q finishes.

      --wait starts him resting on his charger until he is told to come out. --all-day sends him out again by himself once he has
      charged, while the room is lit and nobody has told him to be quiet.
Say:  "good night" or "go home, it's late": he stays put until the lights are on in the morning or you say "good morning".
      "Stay quiet for an hour", "until tomorrow", "until half 9": the same, until then.
      "Hey Jarvis", then "go to your charger", "leave your charger", "stay there", "keep looking at me", "carry on", or
      anything else you'd like him to do: "come here", "do a spin", "go to the far corner", "push your block".

Start him on his charger or his start spot. The owner starts it and stays beside him while he is out. Those orders
are all that speech can do to his driving (owner agreed). They are matched here, word for word, from what the
mic heard. Any other order goes to a separate Claude that sees only the owner's spoken words and can only pick from the
moves in jarvis_orders.py. The Claude that reads emails and messages can't drive him.
"""

import json
import threading
import os
import ctypes
import argparse
import faulthandler
import math
import msvcrt
import queue
import random
import socket
import re
import struct
import sys
import tempfile
import time
import wave
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from zlib import crc32

import pycozmo
from pycozmo import lights

import cozmo_desk
import cozmo_listen as listen
import cozmo_log
import cozmo_profile
from block_games import BlockGames
from block_play import CARRY, CROWDED
from cozmo_desk import (CHECK_EVERY, FENCE, FRONT_EDGE, HALF_WIDTH, LOGO_BEHIND, MONITOR_LEFT, MONITOR_OUT, MOUSE_PAD_LEFT, NOSE,
                        OPEN_WALLS, REAR, RIGHT_EDGE, SEAT, Desk, after_turn, can_go, fits, is_parked,
                        RAMP_TILT, on_charger, plan_turn, reach_gap, view_of)
from cozmo_edges import Edges
from cozmo_faces import Eyes
from cozmo_explore import MAX_TILT, SPEED, Called, StopRun
from cozmo_face import FaceFinder, Follower
from cozmo_light import Light
import cozmo_morning
from cozmo_morning import Morning
from cozmo_moods import Moods
from cozmo_map import MapFeed
from cozmo_marker import HEAD_ANGLE
from cozmo_night import DARK, LIGHT, NightEyes
from cozmo_say import robot, talking_lock
from cozmo_screen import Screen, full
from cozmo_sleep import Sleeping, asleep
from owner import NAME
from cozmo_test import on_cozmo_network
import jarvis_link
from jarvis_link import link
from jarvis_when import SAID
from jarvis_orders import Interpreter, check as orders_check
from jarvis_rest import EARLIEST

GO_HOME_BELOW = 3.6  # volts, standing still. Run flat he passed this at about 74 minutes and died at 81
BATTERY_LOG = Path(__file__).resolve().parent / "battery.jsonl"
SAG_V = 0.05  # his voltage reads up to 0.04 lower while he moves (112 moments in battery.jsonl)
HOME_EARLY = 3.7  # the same with --all-day
STOP_BELOW = 3.42  # he dies at 3.39. Lasting this low while driving ends the run
MAX_MINUTES = 80
HOME_FILE = Path(__file__).resolve().parent / "alive.home"  # create it to call him home, as if told by voice. It can only do that
STATE_FILE = HOME_FILE.with_name("alive_state.json")  # how he is, for anything that wants to tell the owner he needs a hand. See note()
STOP_FILE = HOME_FILE.with_name("alive.stop")  # create this and the program ends, once he is on his charger
GESTURE_EVERY = (6, 16)  # seconds between little movements. The owner wants more of them
LOOK_UP = 32  # degrees, towards the face of someone sitting at the desk

# Spoken with Windows' own voice, so nothing here uses Claude. Never put his name in these: it would wake him.
# No jokes or chatter: "this isn't a toy but meant to be a useful companion" (the owner). So he only speaks up by himself when it is
# of some use to them. Anything not here is just a face.
LINES = {
    "tired": ["My battery is low, so I'm going to charge."],
    "picked up": ["I've been picked up, so I've stopped."],
    "lost": ["I'm stuck. Could you put me back on my charger?"],
    "tipped": ["I went too high and tipped over. Now I know my limit. Could you put me back on my charger?"],
}
# Notes in Hz for his little noises.
SOUNDS = {"happy": (880, 1175, 1568), "curious": (660, 880), "surprised": (1047, 1568), "sleepy": (587, 494, 392)}


ORDERS = {
    "home": r"(go|get|head|drive)( back| on)*( home| to bed| (to|on|onto) (your|the) (charger|charge|dock))"
            r"|back (to|on|onto) (your|the) charger|park yourself|(go (and )?)?(re)?charge( yourself)?|(back )?home",
    "out": r"(leave|get off|come off|drive off|go off) (your|the) (charger|dock)|(go|come) (and )?(out|explore|roam|wander|wonder|play)"
           r"|go for a (walk|drive|wander|wonder)|start (exploring|roaming)",
    "stay": r"stop( it| right there)?|halt|freeze|whoa|stay (there|here|still|put)|stop (moving|driving|there)|don't move|stand still|wait there",
    "look": r"(keep |start )?(look|looking|watch|watching|star|staring)( at)? (me|my face)|(keep )?follow(ing)? my face"
            r"|keep your eyes on me|don't look away",
    "carry on": r"carry on|keep (going|exploring)|you can (go|move)( now)?",
}


def find_order(heard: str) -> str | None:
    """Which order this is, if any. Only short, direct ones: "when do I go home" isn't an order to him."""
    text = " ".join(re.findall(r"[a-z']+", heard.lower().replace("\u2019", "'")))
    text = re.sub(r"^((hey|jarvis|okay|ok|right|please|now|can you|could you|will you|just) ?)+", "", text)
    text = re.sub(r"( (please|now|jarvis|then|thanks|thank you))+$", "", text)
    for order, pattern in ORDERS.items():
        if re.fullmatch(pattern, text):
            return order
    return None


BESIDE_MM = 38  # from him to the middle of a block, whose corners are 31 from it. Told to turn or back up, he comes no nearer than this
DRIVING = {"morning", "feel_right", "see_corners", "feel_drift", "go", "come_here", "forward", "back", "turn", "face_me", "find_block", "find_blocks", "push_block", "pick_up", "put_down",
           "stack", "unstack", "roll_block", "bring_in", "play"}
WISHES = {"stay": "stay", "keep_looking": "look", "home": "home"}


DOING = (f"You are out exploring {NAME}'s desk by yourself and have stopped to talk. You wander where you like and go home to your "
         "charger when your battery is low. ")


class GoHome(Exception):
    """He was told to go to his charger."""


OWED_S, OWED_V = 900, 3.8  # an order he couldn't do for being lost is still done after he has parked, if it's this fresh and he has this much battery
PUT_BACK = "I can't feel my charger. Push me right back until I'm charging, then ask again."


class Orders:
    """What he has been told to do, and what he says back."""

    def __init__(self):
        self.where, self.wish = "home", None  # where: "out", "home", or "lost" once a run has gone wrong
        self.plan = None  # moves from jarvis_orders.py, waiting to be done
        self.finding = lambda: ""  # what stops him doing anything just now, if he has lost his place
        self.owed = None  # (when, moves) he took on and hasn't started
        self.volts = 0.0  # his battery as he last set off home, as it reads high on the charger
        self.stuck = None  # why his last run stopped away from his charger, where, and which block he held
        self.place = "Cozmo is parked on his charger."
        self.ai = Interpreter()

    told_stay = False  # whether he was told to stay put in so many words, not just waiting a moment after a job

    def think(self, claude: str, heard: str) -> dict | None:
        return self.ai.plan(claude, heard, self.place() if callable(self.place) else self.place)

    def take(self, plan: dict | None) -> str:
        """Accept a checked plan, to be done once he has stopped talking, and return what to say."""
        self.plan = None
        if plan is None:
            return ""
        self.owed = None
        moves = plan["moves"]
        print("Order:", ", ".join(m["do"] for m in moves) or "nothing he can do", flush=True)
        if not moves:
            return plan["say"]
        if self.where == "lost":
            return PUT_BACK
        if self.where == "home":
            if all(m["do"] in ("home", "stay", "keep_looking") for m in moves):
                return "I'm already on my charger."
            self.wish = "out"
            listen.rest.end()
        moves = [m for m in moves if m["do"] not in ("out", "carry_on")]
        if self.where == "out":
            self.wish = None
        self.plan = moves or None
        # He said "Making a stack" and "Picking up a block" while all he did was look for his charger, and then stopped.
        if self.plan and (why := self.finding() if self.where == "out" else ""):
            self.owed = time.monotonic(), self.plan
            return f"{why} I have to find it first, then I'll do that."
        return plan["say"]

    def hear(self, heard: str) -> str | None:
        told = listen.study.hear(heard)
        if told and told[0] == "wait":
            return told[1]  # only a question about it, so whatever he was doing goes on
        told = told or listen.rest.hear(heard)
        if told:
            print(f"Order: {told[0]}", flush=True)
            self.plan = None
            if told[0] == "rest":
                if self.where == "lost":
                    return told[1] + " I'm not on my charger, though."
                if self.where == "out":
                    self.wish = "home"
            elif told[0] == "wake" and self.where == "home" and "I'm up" in told[1]:
                self.wish = "out"
            return listen.morning(heard, listen.good_night(told[1]))
        order = find_order(heard)
        if order is None:
            return listen.morning(heard, None)
        print(f"Order: {order}", flush=True)
        if self.where == "lost":
            return PUT_BACK if order in ("home", "out") else "I'm not moving."
        if self.where == "home":
            if order in ("out", "carry on"):
                self.wish = "out"
                listen.rest.end()  # he was told so himself, so that's the end of any quiet time
                return "Finally. Mind your fingers."
            return "Okay." if order == "stay" else "I'm already on my charger."
        if order == "out":
            self.wish = None
            return "I'm already out. Keep up."
        self.wish = {"home": "home", "stay": "stay", "look": "look"}.get(order)
        self.told_stay = order == "stay"
        return {"home": "Fine. Heading home.", "stay": "Staying put.", "look": "Eyes on you.", "carry on": "Off I go, then."}[order]


orders = Orders()
seat = list(SEAT)  # where the owner's face is, corrected each time he finds it
STAY_MINUTES = 5  # then he carries on
HOLD_BLOCK_S = 120  # the same with a block on his lift, before he puts it down
MOST_TURNING = 11.0  # radians. He loses about 2 mm of his place for each one, so then he checks it by the logo
HOLD_S = 30  # how long he waits for more after an order that moved him


RESUMES = {"stack", "unstack", "pick_up", "put_down", "find_block", "find_blocks", "roll_block", "bring_in", "play", "practice", "go", "come_here", "put_aside"}
# Orders he can take up again where he left off, after answering a question. Doing the others twice would take him further than he was told


class Attention:
    """Listens for his name while he is handling a block (the owner asked). Only his name: what comes after it stays in the queue
    until he gets to a still moment, a few seconds at most, and then he answers. At all other times the main program has the mic."""

    def __init__(self, me):
        self.me, self.heard, self.done = me, False, threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self) -> None:
        while not self.done.wait(0.05):
            ears = self.me.ears
            with ears.lock:
                if not self.heard and self.me.handling and not self.me.talking and ears.wake_waiting(listen.WAKE_THRESHOLD):
                    self.heard = True
                    self.me.cli.set_all_backpack_lights(lights.blue_light)  # he has heard

    def close(self) -> None:
        self.done.set()
        self.thread.join(1)


class Character(Moods, Morning, Edges, BlockGames):
    """His face, noises, remarks and little movements. Everything here happens with his wheels still, apart from wiggle."""

    hooked = False  # --hooked
    nudge = 0.0  # --nudge
    barred = 0  # --barred
    steps = None  # --steps

    def __init__(self, cli, desk, ears, whisper, claude, history, asked, quiet: bool):
        self.cli, self.desk, self.ears, self.quiet = cli, desk, ears, quiet
        self.brain = (ears, whisper, claude, history, asked)
        self.last_line, self.going_home, self.stopped = None, False, False
        self.alone = False  # nobody may be there (--all-day)
        self.unfinished = None  # practice he was called away from, taken up again if nobody said anything
        self.ready = False  # off the charger and sure of his place, so orders to drive can be done
        self.hold = STAY_MINUTES * 60
        self.start_blocks()
        self.talking = self.answered = False  # answered: he has just heard an order, so he needn't ask what's wanted
        self.attention = Attention(self)
        self.screen = Screen(cli, lambda: listen.on_show(out=True), lambda: self.face("Neutral"))
        self.eyes = cli.eyes = Eyes(cli, self.screen)
        self.sounds = tempfile.TemporaryDirectory()
        for name, notes in SOUNDS.items():
            self.write_sound(Path(self.sounds.name) / f"{name}.wav", notes)
        now = time.monotonic()
        self.next_play = now + 20
        self.next_gesture = now + 5
        self.next_lane = 0.0
        cli.set_volume(listen.loudness.sounds(listen.rest.kind == "night"))
        cli.gaze = LOOK_UP
        self.finder = FaceFinder(cli)

    @staticmethod
    def write_sound(path: Path, notes) -> None:
        rate, samples, phase = 22050, [], 0.0
        for note in notes:
            count = int(rate * 0.11)
            for i in range(count):
                phase += 2 * math.pi * note * (1 + 0.06 * i / count) / rate  # a slight upward chirp
                samples.append(int(11000 * min(1.0, i / 200, (count - i) / 600) * math.sin(phase)))
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(struct.pack(f"<{len(samples)}h", *samples))

    def face(self, name: str) -> None:
        if name == "Neutral" and self.screen.busy():  # back to the countdown
            return self.screen.free()
        self.eyes.show(name)

    def noise(self, name: str) -> None:
        if listen.silent():
            return
        self.cli.set_volume(listen.loudness.sounds(listen.rest.kind == "night"))
        self.cli.play_audio(str(Path(self.sounds.name) / f"{name}.wav"))

    def head(self, degrees: float, wait: float = 0.5) -> None:
        self.cli.set_head_angle(math.radians(degrees), max_speed=3.0)
        time.sleep(wait)

    def settle(self) -> None:
        """Head and lift back where his camera needs them before he drives or looks for the logo."""
        self.cli.set_head_angle(HEAD_ANGLE, max_speed=3.0)
        height = CARRY if self.holding else 32.0
        self.cli.set_lift_height(height)
        self.face("Neutral")
        time.sleep(0.1)  # for his next report
        end, up = time.monotonic() + 0.6, lambda: 45 + 66 * math.sin(self.cli.lift_position.height.mm)  # pycozmo gives its angle there, not mm
        while time.monotonic() < end and (abs(up() - height) > 2.5 or abs(self.cli.head_angle.radians - HEAD_ANGLE) > 0.04):
            time.sleep(0.02)

    def called(self) -> bool:
        """Whether somebody wants him. It stays true until he answers: it used to be true once, and spot_blocks() asked, skipped its look and
        left it at that, so he heard his name and drove on (3 of 6 pretend calls)."""
        if self.desk.busy:
            return False
        if not self.attention.heard and self.ears.wake_waiting(listen.WAKE_THRESHOLD):
            self.attention.heard = True
        return self.attention.heard or HOME_FILE.exists() or listen.timers.ready() or link.waiting() or bool(link.words)

    def do(self, action, *args):
        """Do something, stopping to talk whenever he's called, then have another go at it."""
        while True:
            try:
                return action(*args)
            except Called:
                self.talk()
                again = True
            except listen.Interrupted:  # cut off mid-remark, so don't say it again
                self.talk()
                again = False
            if not self.going_home and (orders.wish == "home" or self.alone and not orders.plan and listen.in_bed()):  # asked to wake them, he went on to a block first, 20 s of motors (pretend run)
                raise GoHome
            if not again:
                return None

    def follow(self) -> Follower:
        """Look for the owner's face, and keep looking at it, while he listens and talks. Use it with "with".

        On his charger, or after an emergency stop, only his head moves.
        """
        desk = self.desk
        still = self.stopped or desk.parked or on_charger(self.cli)
        first, met = [True], []

        def turn(left: float) -> bool:
            if first[0]:  # nothing seen yet, so start from where the owner was last
                first[0] = False
                left = desk.way_to(seat) - desk.where()[2]
            return desk.face_way(desk.where()[2] + left)

        def seen(left: float) -> None:
            if not met:
                met.append(True)
                desk.say("  found a face")
            first[0] = False
            x, y, heading = desk.where()
            away = math.hypot(seat[0] - REAR - x, seat[1] - y)  # he can't tell how far, so keep what he believed
            place = x + REAR + away * math.cos(heading + left), y + away * math.sin(heading + left)
            link.face = [round(time.time()), *(round(v / 10) for v in place)]  # for the app's map
            if not still:
                seat[:] = place

        self.cli.enable_camera(False)  # it asks for single pictures instead
        follower = Follower(self.cli, self.finder, None if still else turn, seen)
        return follower

    @contextmanager
    def watching(self):
        """Following the owner's face, with the mic left alone and the desk rules still holding."""
        desk = self.desk
        was_busy, desk.busy = desk.busy, True  # turning mustn't use up what the mic hears: it may be the question
        follower = self.follow()
        try:
            with follower:
                yield follower
        finally:
            desk.busy = was_busy
            self.cli.enable_camera()
            if follower.turns > 2:  # all that turning blurs his sense of place, so check it soon
                desk.unseen = max(desk.unseen, CHECK_EVERY - 1)
        if follower.trouble:
            raise follower.trouble

    def chat(self) -> bool:
        """Answer where he stands, in the middle of something: no turning to look, and a block stays on his lift. True if it was only
        talk, so he can carry on with what he was doing."""
        was, self.cli.following = getattr(self.cli, "following", False), True  # leaves his head alone
        self.talking = True
        self.cli.enable_camera(False)  # the Wi-Fi is needed for his voice
        self.face("Surprise")
        try:
            self.answer()
            if not listen.last_heard.strip(" .") and self.attention.heard:  # only his name so far, some seconds ago, so ask what's wanted
                self.answer()
        finally:
            self.attention.heard = self.talking = False
            self.cli.following = was
            self.cli.set_backpack_lights_off()
            self.face("Neutral")
            self.cli.enable_camera()
        self.answered = bool(orders.plan or orders.wish)
        time.sleep(0.5)  # for his camera
        return not self.answered

    def must_go(self) -> str:
        """Why he should drop his game and go home, or "". Dark: he is out by himself and the lights went off a while ago, so somebody may be
        going to sleep, unless they have just talked to him. Tired: a stubborn block can take minutes, and from 3.6 V he has about seven."""
        dark = cozmo_desk.body.get("dark")
        if self.going_home:
            return ""
        if self.alone and dark and time.monotonic() - dark > DARK_S and time.time() - listen.spoken_to > 300:
            return "dark"
        if self.alone and listen.in_bed():
            return "dark"  # they asked to be woken, so they are going to sleep: home, without a word
        return "tired" if 0 < self.cli.battery_voltage < GO_HOME_BELOW - SAG_V else ""

    def breather(self) -> None:
        if self.must_go():
            raise GoHome
        if text := listen.due_now():  # an alarm can't wait until he's done with a block
            self.announce(text)
            was, self.cli.following = getattr(self.cli, "following", False), True  # leave his head alone
            talking, self.talking = self.talking, True
            self.cli.enable_camera(False)  # the Wi-Fi is needed for his voice
            try:
                listen.say(self.cli, self.ears, text)
            except listen.Interrupted:
                self.attention.heard = True
            finally:
                self.cli.following, self.talking = was, talking
                self.cli.set_backpack_lights_off()
                self.cli.enable_camera()
            time.sleep(0.5)  # for his camera
        if link.waiting() or self.attention.heard and not self.chat():
            raise Called

    def tell(self, text: str, face: str = "Happiness") -> None:
        was, self.talking = self.talking, True
        try:
            super().tell(text, face)
        finally:
            self.talking = was

    def talk(self) -> None:
        """Answer, looking at the owner, and do what he's told. Then stay or keep looking until told otherwise."""
        if (listen.timers.ready() or link.words) and not self.attention.heard and not HOME_FILE.exists() and not link.waiting():  # nobody called: a timer has gone off, or there's an answer to say
            try:
                return self.tell_due()
            except listen.Interrupted:
                pass  # now they have
        link.mine = link.waiting() and not self.attention.heard  # from the app: nobody has said anything, so he doesn't listen for a question
        self.attention.heard = False
        was_own, self.own_idea = self.own_idea, False  # what he's told to do, he may talk about
        self.face("Surprise")
        try:
            self.talk_and_obey()
            if self.holding and self.ready:
                self.put_aside()  # he doesn't wander or park with a block in the air
        finally:
            self.own_idea = was_own
            self.ears.flush()
            self.settle()
            self.hold = STAY_MINUTES * 60

    def talk_and_obey(self) -> None:
        desk, asked, follow_up = self.desk, not self.answered and not link.mine, False
        self.answered = False
        while asked or link.waiting() or orders.wish in ("stay", "look") or (orders.plan and self.ready):
            if HOME_FILE.exists():
                HOME_FILE.unlink(missing_ok=True)
                desk.say("  called home by the file alive.home")
                orders.plan, orders.wish, self.unfinished = None, "home", None
                return
            if link.waiting() and not asked:
                orders.plan = orders.wish = None
                link.give(orders)
                continue
            if orders.plan and self.ready:
                try:
                    self.run_plan()
                    asked = follow_up = not link.mine  # he may want something else straight away
                except (Called, listen.Interrupted):
                    orders.plan, orders.wish, asked, follow_up = None, None, self.attention.heard or not link.waiting(), False
                    self.attention.heard = False
                if orders.wish == "home":
                    return
                continue
            if link.mine and orders.wish == "stay" and not asked:
                asked = self.wait_for_app()
                continue
            if orders.wish == "look" and self.ready and not self.holding and math.dist(desk.where()[:2], desk.hub) > 60:
                was_busy, desk.busy = desk.busy, True
                try:
                    self.settle()
                    desk.go_to(*desk.hub)  # the roomiest place, as he may be turning about for a while
                finally:
                    desk.busy = was_busy
            with self.watching() as follower:
                if asked:
                    asked = False
                    self.answer(follow_up)
                    practice, self.unfinished = self.unfinished, None
                    if practice and not orders.plan and not orders.wish and not listen.last_heard.strip(" ."):
                        desk.say("  nobody said anything, so on with the practice")  # r96: a noise made him drop it and wander
                        orders.plan = practice
                    if orders.plan:
                        continue
                if orders.wish != "look" or not self.ready or math.dist((desk.x, desk.y), desk.hub) <= 60:
                    self.wait_for_orders(follower)

    def wait_for_app(self) -> bool:
        """After an order from the app: stand still with his camera on until the next one. He doesn't turn to look for a face, as whoever is
        watching wants him to stay as they left him. True if his name was called."""
        start = time.monotonic()
        self.cli.enable_camera()
        while orders.wish == "stay" and not orders.plan and not link.waiting() and not HOME_FILE.exists():
            time.sleep(0.05)
            link.nod(self.cli)
            self.desk.driver.check()  # picked up, or out of battery
            if self.attention.heard or self.ears.wake_waiting(listen.WAKE_THRESHOLD):
                self.attention.heard, orders.wish = False, None
                return True
            if listen.timers.ready() or link.words:
                self.tell_due()
                self.cli.enable_camera()
            if 0 < self.cli.battery_voltage < GO_HOME_BELOW or time.monotonic() - start > STAY_MINUTES * 60:
                orders.wish = None
        if link.tilted:
            link.tilted = False
            self.settle()
        return False

    def wait_for_orders(self, follower: Follower) -> None:
        """Stay, or keep looking, and still answer, until told otherwise."""
        wish, start = orders.wish, time.monotonic()
        while orders.wish == wish and wish in ("stay", "look") and not orders.plan:
            time.sleep(0.05)
            self.desk.driver.check()  # picked up, or out of battery
            if HOME_FILE.exists() or link.waiting():
                return  # talk_and_obey() sees to it
            if follower.trouble:
                raise follower.trouble
            text = listen.due_now()
            if text:
                listen.say(self.cli, self.ears, text)
                if listen.asks(text, self.brain[3]):
                    self.answer(follow_up=True)
            if self.ears.wake_waiting(listen.WAKE_THRESHOLD):
                orders.told_stay = False
                self.answer()
                if orders.told_stay:  # a question isn't an order to stay: after "what song is playing?" he stood still for 5 minutes
                    self.hold = STAY_MINUTES * 60
                start = time.monotonic()
            elif key() == "h":
                orders.wish = "home"
            elif 0 < self.cli.battery_voltage < GO_HOME_BELOW or (
                    wish == "stay" and time.monotonic() - start > self.hold):
                orders.wish = None

    def answer(self, follow_up: bool = False) -> None:
        link.mine = False
        lost = orders.finding()
        listen.doing = (f"You have lost your place on the desk and are looking for your charger. {lost} " if lost else DOING) + self.status().replace("Cozmo is", "You are").replace("He doesn't", "You don't").replace(
            "he last", "you last")
        was, self.talking = self.talking, True
        try:
            listen.converse(self.cli, *self.brain, follow_up)
        finally:
            self.talking = was
        self.ears.flush()

    def obey(self) -> None:
        """Do an order given while he was still on his charger, then wait for more."""
        if not orders.plan:
            return
        self.run_plan()
        if orders.wish == "home":
            raise GoHome
        if link.mine and orders.wish == "stay":
            self.attention.heard = self.wait_for_app()
            if link.waiting() or self.attention.heard:
                raise Called
        elif orders.wish:
            with self.watching() as follower:
                self.wait_for_orders(follower)
        if self.holding and not orders.plan:
            self.put_aside()
        if orders.plan or orders.wish:
            raise Called  # told something new meanwhile, so carry on as if he'd been called

    def run_plan(self) -> None:
        plan = orders.plan
        try:
            self.do_plan()
        except Called:
            self.unfinished = plan if plan and any(m["do"] == "practice" for m in plan) else None
            raise

    def do_plan(self) -> None:
        """Do the moves he was told to. Calling him stops it. All driving goes through the fence checks in cozmo_desk.py."""
        moves, orders.plan = orders.plan, None
        if not moves:
            return
        if orders.owed and moves is orders.owed[1]:
            orders.owed = None
        self.cli.enable_camera()
        self.settle()
        first = next((m["do"] for m in moves if m["do"] in ("home", "find_block", "push_block", "stack", "put_down")), "")
        if self.holding and first in ("home", "find_block", "push_block"):
            moves = [{"do": "put_down"}] + moves
        apart = False
        for move in moves:
            if self.desk.driver.called():
                raise Called
            if apart and move["do"] == "put_down" and not self.holding:  # that was for the block he'd have taken off
                continue
            if 0 < self.cli.battery_voltage < GO_HOME_BELOW:
                self.desk.say("Battery low, so the rest of that will have to wait.")
                orders.wish = "home"
                return
            do = move["do"]
            if do in ("carry_on", "out"):  # nothing to do: he goes back to wandering by himself
                continue
            if do in WISHES:
                orders.wish = WISHES[do]
                self.hold = STAY_MINUTES * 60
                return
            while True:
                try:
                    worked = getattr(self, "do_" + do)(**{k: v for k, v in move.items() if k != "do"})
                    break
                except (Called, listen.Interrupted):
                    if self.answered or HOME_FILE.exists() or link.waiting() or do not in RESUMES or not self.chat():
                        raise
                    self.desk.say(f"  back to it: {do}")
            if self.holding and do in ("go", "come_here", "forward", "back", "turn") and not self.still_holding():
                worked = False
            if worked is False and do == "unstack" and self.apart:  # somebody took them apart, so that's done (he dropped the rest and went home)
                apart = True
                self.tell("They're already apart.")
                continue
            if worked is False:  # no use going on with the rest, unless it was to go home
                if moves[-1]["do"] == "home":
                    orders.wish = "home"
                    return
                break
        if any(m["do"] in DRIVING for m in moves):
            orders.wish, self.hold = "stay", HOLD_BLOCK_S if self.holding else HOLD_S

    def sure_of_place(self) -> None:
        """Check his place by the logo if it has been a while."""
        desk = self.desk
        if desk.unseen < CHECK_EVERY and desk.since["all_turn"] - desk.since["vouched"] < MOST_TURNING:
            return
        self.settle()  # head and lift where the logo can be seen
        if not desk.glance():
            if not self.to_hub():
                desk.say("  couldn't get to the middle to check his place")
                if not self.holding or desk.unseen < 2 * CHECK_EVERY:
                    return  # searching for the logo from anywhere else would only get him lost
                self.do_put_down()  # he gets about more easily without it
                if not self.to_hub():
                    return
            desk.face(math.pi)
            desk.search()
        desk.unseen = 0
        if desk.lost:
            desk.lost = False
            keep = (self.holding, *(self.stacked or ()))
            self.known = {n: k for n, k in self.known.items() if n in keep}
            self.marks, self.strangers = {}, []
            self.share()
            desk.say("  he was lost, so he's forgetting where the blocks were and will look again")

    def go_near(self, tx: float, ty: float) -> None:
        """Drive to the nearest place to this that he can safely reach, by way of the hub if need be."""
        desk = self.desk
        self.sure_of_place()
        xs, ys = [w[0] for w in OPEN_WALLS], [w[1] for w in OPEN_WALLS]
        spots = [(x, y) for x in range(int(min(xs)), int(max(xs)), 15) for y in range(int(min(ys)), int(max(ys)), 15)]
        spots.sort(key=lambda s: math.dist(s, (tx, ty)))
        x, y, heading = desk.where()
        for start, first in (((x, y, heading), False), ((*desk.hub, None), True)):
            sx, sy, facing = start
            if math.dist((sx, sy), (tx, ty)) < 25:
                if first:
                    desk.go_to(*desk.hub)
                return
            for spot in spots[:250]:
                if desk.reachable(sx, sy, facing if facing is not None else math.atan2(sy - y, sx - x), *spot):
                    direct = math.dist(spot, (tx, ty))
                    if not first and direct > 60 and direct > math.dist(spots[0], (tx, ty)) + 60:
                        break  # the hub may give a better way
                    if first:
                        desk.go_to(*desk.hub)
                    desk.go_to(*spot)
                    desk.unseen += 1
                    desk.visited.append(spot)
                    return
        desk.say("He can't find a way there.")

    def do_go(self, out: float, right: float) -> None:
        self.go_near(out * 10 - REAR, right * 10)

    def do_come_here(self) -> None:
        self.go_near(seat[0] - REAR, seat[1])
        self.do_face_me()

    def do_face_me(self) -> None:
        self.desk.face_way(self.desk.way_to(seat))

    def do_forward(self, cm: float) -> None:
        x, y, heading = self.desk.where()
        for far in range(int(cm * 10), 9, -10):
            spot = x + far * math.cos(heading), y + far * math.sin(heading)
            if can_go(x, y, heading, *spot):
                self.desk.go_to(*spot)
                self.desk.unseen += 1
                return
        self.desk.say("No room to go forward.")

    def beside(self, x: float, y: float, heading: float) -> float:
        """How near he'd be to the nearest block he knows of, standing there. Backing up a little at a time he got right beside one, and then swept it along as he
        turned (a pretend run). Near the edge that could push it off."""
        blocks = [b.middle() for n, (b, _) in list(self.known.items()) if n != self.holding] + ([self.maybe_loose] if self.maybe_loose else []) + self.strangers
        return min((reach_gap(x, y, heading, b) for b in blocks), default=math.inf)

    def turn_clears(self, x: float, y: float, start: float, degrees: float) -> bool:
        steps = max(1, int(abs(degrees) / 5))
        least = min(BESIDE_MM, self.beside(x, y, start) - 1)  # already closer than that, he may turn as long as he gets no closer
        ways = [start + math.radians(degrees * i / steps) for i in range(1, steps + 1)]
        return all(self.beside(*after_turn(x, y, start, way), way) >= least for way in ways)  # with a block up, his tail swings wide

    def do_back(self, cm: float) -> None:
        x, y, heading = self.desk.where()
        clear, least = 0, min(BESIDE_MM, self.beside(x, y, heading))
        while clear < cm * 10 and fits(*(back := (x - (clear + 10) * math.cos(heading), y - (clear + 10) * math.sin(heading), heading)), 8, OPEN_WALLS) \
                and self.beside(*back) >= least:
            clear += 10
        if not clear or self.desk.driver.back_room() <= 0:  # travel() wouldn't, and this says so
            return self.desk.say("No room to go back.")
        self.desk.driver.travel("back", clear, self.desk.staying_in())
        self.desk.unseen += 1

    def do_turn(self, degrees: float) -> None:
        """In parts, as he takes the short way round to any direction. Positive is to his left."""
        parts = max(1, math.ceil(abs(degrees) / 120))
        x, y, start = self.desk.where()
        if any(plan_turn(x, y, start + math.radians(degrees * i / parts), start + math.radians(degrees * (i + 1) / parts)) is None
               for i in range(parts)) or not self.turn_clears(x, y, start, degrees):
            self.to_hub()  # no room here, so do it in the middle, starting from the way he faced
            self.desk.face_way(start)
            if not self.turn_clears(*self.desk.where(), degrees):
                return self.desk.say("No room to turn that way, with a block so close.")
        for i in range(1, parts + 1):
            if not self.desk.face_way(start + math.radians(degrees * i / parts)):
                return self.desk.say("No room to turn that way.")
        self.desk.unseen += 1

    def do_nod(self) -> None:
        for degrees in (35, 5, 35, 5):
            self.head(degrees, 0.35)
        self.settle()

    def do_shake_head(self) -> None:
        """His neck only goes up and down, so it's a small shake of his whole body."""
        self.wiggle()

    def do_look_up(self) -> None:
        self.head(42, 1.5)

    def do_look_down(self) -> None:
        self.head(-20, 1.5)

    def do_lift(self) -> None:
        if self.holding:
            return
        self.cli.set_lift_height(80.0, max_speed=4.0)
        time.sleep(1)
        self.settle()

    def do_wiggle(self) -> None:
        self.wiggle()

    def do_dance(self) -> None:
        listen.dance(self.cli)
        self.settle()

    def do_wait(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.desk.driver.check()
            if self.desk.driver.called():
                raise Called
            time.sleep(0.05)

    def put_aside(self) -> None:
        """Put down a block he is still carrying, out of the way of the charger."""
        if not self.holding:
            return
        was_busy, self.desk.busy = self.desk.busy, True
        crowded = None if self.leave_open else next((b for b, _ in self.known.values() if b.number != self.holding and b.middle()[1] < CROWDED), None)
        self.leave_open = self.leave_open or crowded  # he'll want to pull that one in next (r155)
        try:
            if not self.known:
                self.sure_of_place()
                self.find(but=(self.holding,))  # so he doesn't back into one (r83)
                if not self.holding:
                    return
            for spot in ((200, -40), (200, 30), (321, -145), (281, -45), (266, 35)):  # out of the way, if the other blocks leave room
                if self.way_to_put(aside=True) is not None:
                    break
                self.go_near(*spot)
            if not self.do_put_down(aside=True):
                for spot in ((200, 30), (200, -40), (266, 35), (281, -45), self.desk.hub):  # anywhere that's safe, as he can't park with it
                    if not self.holding:
                        break
                    self.desk.say("  trying somewhere else to put it down")
                    if self.go_near(*spot) is not False and self.way_to_put() is not None and self.do_put_down():
                        break
        finally:
            self.desk.busy = was_busy
            if crowded:
                self.leave_open = None

    def do_put_aside(self) -> bool:
        """For practising by himself (--do). Not one of the spoken orders."""
        other = next((b for n, (b, _) in self.known.items() if n != self.holding), None)  # he'll want that one next, so its way stays clear
        self.leave_open, self.open_sides = other, (0, 1, -1, 2) if other else (0,)
        try:
            self.put_aside()
        finally:
            self.leave_open, self.open_sides = None, (0,)
        return not self.holding

    def take_steps(self, steps: list) -> None:
        """--steps: short drives chosen from his last picture, to get him out of a corner. Every edge and fence stop still holds.
        Then he looks for the logo and the run ends where he stands."""
        desk = self.desk
        desk.busy = True
        self.cli.enable_camera()
        for name, *n in steps:
            if name == "go":
                print("  step:", desk.go_to(n[0] * 10 - REAR, n[1] * 10), flush=True)
            elif name == "face":
                desk.face(math.radians(n[0]))
            elif name == "back":
                print("  step:", desk.driver.travel("back", min(150, n[0] * 10), desk.staying_in(), speed=SPEED), flush=True)
            elif name == "inch":  # degrees to turn, then cm forward: out from beside the monitor, where the fence is 30 mm short of it (r177)
                x, y, way = desk.where()
                if not (x < 200 and y < -30 and math.cos(way + math.radians(n[0])) < -0.5):
                    raise StopRun("inching is only for beside the monitor, facing the charger")
                close = lambda: desk.ok(-22.0)
                turned = not n[0] or desk.driver.turn(math.radians(max(-40, min(40, n[0]))), close)
                print("  step: turned", turned, desk.driver.turn_ended, flush=True)
                if not turned:
                    raise StopRun("no room to inch out")
                print("  step:", desk.driver.travel("forward", min(70, n[1] * 10), close, speed=SPEED), flush=True)
            elif name == "push":  # what is right in front of him, and only away from both drops: towards the charger's side or the owner's left
                way, far = desk.where()[2], min(80, n[0] * 10)
                if math.cos(way) > 0.2 or math.sin(way) > 0.2:
                    raise StopRun("that push would be towards an edge")
                print("  step:", self.drive_in(far, desk.staying_in()), flush=True)
            elif name == "bring_in":  # carry the block in front of him out to open desk
                time.sleep(1.0)
                self.look(8)
                self.share()
                desk.say(f"  he sees {[(b.number, round(b.x + REAR), round(b.y), round(math.degrees(b.way))) for b, _ in self.known.values()]}")
                if n[0] not in self.known:
                    raise StopRun(f"he can't see block {n[0]} from here")
                print("  step:", self.do_bring_in(n[0]), flush=True)
            elif name == "roll":  # towards him: with its light side facing him, that puts the light underneath and frees the others
                time.sleep(1.0)
                self.look(8)
                self.share()
                desk.say(f"  he sees {[(b.number, round(b.x + REAR), round(b.y), round(math.degrees(b.way))) for b, _ in self.known.values()]}")
                print("  step: rolled", self.do_roll_block(n[0]), flush=True)
        time.sleep(1.0)
        self.look_now(8)
        seen = desk.look(max_twist=75)
        desk.say(f"  steps done: {'he read the logo' if seen is not None else 'he has made out the charger' if desk.far_seen else 'no logo'}")
        raise StopRun("his steps are done")

    def drag_clear(self, mm: int) -> None:
        """--barred: he is nose to nose with a block that stands in front of his charger, too close to see it. Back off, then
        hook it and drag it out, so that he can turn round between it and the charger (after r157)."""
        desk = self.desk
        desk.face(math.pi)
        print("  backed off:", desk.driver.travel("back", mm, lambda: desk.ok(-12.0), speed=SPEED), flush=True)
        time.sleep(0.5)
        self.camera_on()
        for go in range(2):
            self.look(8)
            self.share()
            near = [b for b, _ in self.known.values() if b.middle()[0] < desk.where()[0] and abs(b.middle()[1]) < 90]
            if not near:
                raise StopRun("he can't see the block that should be in front of him")
            block = min(near, key=lambda b: math.dist(b.middle(), desk.where()[:2]))
            desk.say(f"  block {block.number} is {block.middle()[0] / 10 + REAR / 10:.0f} cm out, {block.middle()[1] / 10:+.0f} cm to the right")
            if block.middle()[0] > 215:  # he can turn round to park behind it now
                return
            if not self.pull_in(block) and go:
                return

    def camera_on(self) -> None:
        """Start his camera and wait for a picture. It takes a while to start: in r157 there was no picture yet, and he drove into a block."""
        self.cli.enable_camera()
        end = time.monotonic() + 15
        while not self.look_now(5)[1]:
            if time.monotonic() > end:
                raise StopRun("his camera isn't sending pictures")

    def way_out(self) -> bool:
        """Before he leaves his charger: look straight ahead for a block, and stop short of it.

        He used to drive out without looking, and from his usual spot a block that close is too near to see. In the
        simulator he then pushed it 20 cm towards the front edge."""
        try:
            self.camera_on()  # speaking used to be what switched it on, so on a quiet morning he would have left without looking
        except StopRun as e:
            self.desk.say(f"  {e}, so he's staying on his charger")
            return False
        for go in range(3):
            self.look(5)
            spot = self.desk.hub_clear_of(list(self.desk.blocks) + self.in_front(), in_sight=True)
            if spot:
                if spot != self.desk.hub:
                    self.desk.say(f"  a block is in front of him, so he's only going out to {spot[0]:.0f}")
                self.desk.hub = spot
                return True
            self.tell("There's a block right in front of me. Could you move it?", "Annoyance")
            time.sleep(8)
        self.desk.say("  a block is right in front of his charger, so he's staying on it")
        return False

    def keep_lane_clear(self) -> None:
        """Between games, while he still knows where he is: a loose block in front of his charger hides the logo, and then he's lost
       . So he moves it now, not when he wants to go home."""
        now = time.monotonic()
        if now < self.next_lane or not self.ready or self.holding or self.desk.busy:
            return
        near = [n for n, (b, _) in self.known.items() if abs(b.middle()[1]) < 60 and b.middle()[0] < 130 and n not in (self.stacked or ())]
        if not near:
            return
        self.next_lane = now + 180
        self.desk.say(f"  block {near[0]} is in front of his charger, so he's moving it out of there")
        with self.unasked():
            if self.do_pick_up(near[0]):
                self.put_aside()

    def clear_the_way(self) -> None:
        """Ask for a block to be moved if one is in front of the charger, where he'd reverse into it."""
        def blocked() -> bool:
            spot = self.desk.hub_clear_of(list(self.desk.blocks))
            if spot and spot != self.desk.hub:
                self.desk.say(f"  a block is near, so he'll turn round at {spot[0]:.0f} instead of {self.desk.hub[0]:.0f}")
            self.desk.hub = spot or self.desk.hub
            return spot is None

        for _ in range(2):  # he moves it himself if he can
            if not blocked() or self.stacked:
                break
            # The one he saw last: in r88 he went looking for a block 1 that was really 3, misread, and never touched the real one.
            near = [(when, n) for n, (b, when) in self.known.items() if abs(b.middle()[1]) < 75 and b.middle()[0] < self.desk.hub[0] + 75]
            if not near:
                break
            number = max(near)[1]
            self.desk.say(f"  block {number} is in his way home, so he's moving it")
            with self.unasked():
                lifted = self.do_pick_up(number)
                if lifted:
                    self.put_aside()
            if not lifted and number in self.known:
                self.forget(number)  # look afresh, in case it was never there or is another one
                self.look()
        for _ in range(3):
            if not blocked():
                return
            self.tell("There's a block in my way home. Could you move it?", "Annoyance")
            time.sleep(6)
            for number in [n for n, (b, _) in self.known.items() if abs(b.middle()[1]) < 75]:
                view = self.sight_of(self.known[number][0]) if number in self.known else None
                if view and self.go_view(view):
                    self.look()
        self.settle()

    def remark(self, kind: str, face: str = "Happiness") -> None:
        if self.quiet or listen.silent():
            return
        self.face(face)
        if kind not in LINES:
            return
        self.last_line = random.choice(LINES[kind])
        with self.watching():
            listen.say(self.cli, self.ears, self.last_line)
        self.cli.set_backpack_lights_off()
        self.settle()

    def quiet_or_say(self, text: str) -> None:
        """Say something they are waiting to hear."""
        if self.quiet or listen.silent():
            return
        with self.watching():
            listen.say(self.cli, self.ears, text)
        self.cli.set_backpack_lights_off()

    def idle(self) -> None:
        """Now and then, between drives, do something with a bit of character."""
        if self.desk.driver.called():
            raise Called
        self.tell_due()
        if cozmo_morning.wanted():
            orders.plan, self.answered = [{"do": "morning"}], True
            return self.talk()
        self.keep_lane_clear()
        if self.play_time():
            return
        now = time.monotonic()
        if now >= self.next_gesture:
            self.next_gesture = now + random.uniform(*GESTURE_EVERY)
            self.fidget(("look_about", "stretch", "wiggle", "yawn"))
            self.settle()

    def announce(self, text: str) -> None:
        """Print what he is about to say by himself. Not an answer from the app, which can hold what's in the owner's emails: this goes in his log."""
        if text != listen.jarvis_talk.told:
            self.desk.say(text)

    def tell_due(self) -> None:
        """Say a timer or reminder that has gone off."""
        text = listen.due_now()
        if text:
            self.announce(text)
            with self.watching():
                listen.say(self.cli, self.ears, text)
                asked = listen.asks(text, self.brain[3])
                if asked:
                    self.answer(follow_up=True)
            self.settle()
            if asked and (orders.plan or orders.wish):  # the answer was an order
                self.answered = True
                self.talk()

    def look_about(self) -> None:
        self.face("Surprise")
        self.noise("curious")
        for degrees in (28, -8, 20):
            self.head(degrees)

    def stretch(self) -> None:
        self.face("Happiness")
        self.noise("happy")
        self.cli.set_lift_height(60.0, max_speed=4.0)
        self.head(35, 0.6)

    def yawn(self) -> None:
        self.face("Tiredness")
        self.noise("sleepy")
        self.head(38, 0.8)
        self.face("Asleep")
        self.head(-10, 0.9)

    def wiggle(self) -> None:
        """A happy wriggle, only where there is plenty of room."""
        x, y, heading = self.desk.where()
        swing = math.radians(18)
        if any(plan_turn(x, y, heading, heading + a) is None for a in (swing, -swing)):
            return self.look_about()
        self.face("Excitement")
        self.noise("happy")
        for angle in (swing, -swing, 0):
            self.desk.face(heading + angle)


def key() -> str:
    return msvcrt.getwch().lower() if msvcrt.kbhit() else ""


def log_battery(cli, driver, done) -> None:
    """His voltage every 10 s of a run, in battery.jsonl, to learn how long he really lasts."""
    began = time.time()
    while not done.wait(10):
        with open(BATTERY_LOG, "a", encoding="utf-8") as log:
            log.write(json.dumps({"run": round(began), "s": round(time.time() - began), "v": round(cli.battery_voltage, 3),
                                  "moving": bool(driver.moving), "charging": bool(on_charger(cli))}) + "\n")


def roam(cli, brain, feed, minutes: float, quiet: bool, at=None, holding=None, sure=False, may_fall=(), unsure=False, alone=False) -> bool:
    """One outing. True if he ended up on his charger. unsure: his place may be further out than usual, so he keeps well clear of drops when reversing. alone: nobody may be there to pick him up."""
    orders.stuck = None
    ears = brain[0]
    if at and Character.hooked:  # before his resting tilt is measured
        cli.set_lift_height(CARRY, max_speed=2.0)
        time.sleep(2.0)
    cozmo_desk.body["holding"] = bool(holding)
    desk = Desk(cli, feed, is_parked(cli))
    me = Character(cli, desk, *brain, quiet)
    listen.loading.rest = lambda: me.face("Neutral")
    me.holding = holding
    me.may_fall = tuple(may_fall)
    me.alone = alone
    desk.unsure = unsure
    night = NightEyes(cli, desk.say)
    link.attach(cli)
    link.listen_to(desk)
    link.state = lambda: how_out(cli, desk, me)
    # On the ramp he ignores his name, but what the mic hears is kept, so he answers once he is off it.
    desk.driver.called = me.called
    desk.driver.min_battery = STOP_BELOW
    HOME_FILE.unlink(missing_ok=True)  # left over from an earlier run
    battery_log = threading.Event()
    threading.Thread(target=log_battery, args=(cli, desk.driver, battery_log), daemon=True).start()
    listen.doing = DOING
    listen.jarvis_home.ready().may_look = lambda: orders.where == "out" and not me.talking  # they may well come home while he's out
    orders.where, orders.wish = "out", None
    orders.finding = lambda: "" if me.ready and not desk.seeking or not (at or desk.seeking) else \
        "I can't see my charger, because a block is in front of it." if desk.hidden() else "I can't see my charger just now."
    orders.place = lambda: (f"Cozmo is out on the desk, at out {(desk.x + REAR) / 10:.0f}, right {desk.y / 10:.0f}, facing "
                            + (f"{NAME}." if math.cos(desk.heading) > 0.7 else "the charger." if math.cos(desk.heading) < -0.7
                               else f"{NAME}'s right." if desk.heading > 0 else f"{NAME}'s left.")
                            + " " + me.status())
    try:
        ears.flush()
        why = None
        try:
            if not orders.plan:
                me.do(me.remark, "off")
            desk.look_ahead = lambda: (me.camera_on(), me.look(4), me.share())
            if at:
                desk.x, desk.y, desk.heading = at[0] * 10 - REAR, at[1] * 10, math.radians(at[2])
                desk.home_x, desk.walls, desk.straight_out = LOGO_BEHIND + REAR, OPEN_WALLS, False
                if me.hooked:  # --hooked: his lift is caught on a block, so it stays up until he is clear
                    desk.driver.travel("back", 70, lambda: bool(desk.where()), speed=SPEED)
                    cli.conn.send(pycozmo.protocol_encoder.StartMotorCalibration(head=False, lift=True))  # it was measured against the block (r113)
                    time.sleep(2.5)
                    me.settle()
                if me.nudge:  # --nudge: he backed on to something, so off it, then find out where the blocks are before going anywhere
                    me.stacked = None
                    desk.driver.max_tilt = RAMP_TILT  # his resting tilt was measured up on whatever it is, so coming down off it looks like tipping
                    print("  nudge:", desk.driver.travel("forward" if me.nudge > 0 else "back", abs(me.nudge), lambda: bool(desk.where()), speed=20.0), flush=True)
                    time.sleep(1.0)
                    print(f"  he tips {math.degrees(cli.pose_pitch.radians - desk.driver.rest_pitch):+.1f} degrees from how he was, to {math.degrees(cli.pose_pitch.radians):+.1f}", flush=True)
                    if abs(cli.pose_pitch.radians) > LEVEL:
                        raise StopRun("he still isn't standing level")
                    desk.driver.rest_pitch, desk.driver.max_tilt = cli.pose_pitch.radians, MAX_TILT
                    me.look()
                    for way in (-130, -170, 150, 110) if me.nudge > 0 else ():
                        me.do(desk.face, math.radians(way))
                        me.look()
                    me.share()
                if desk.x < 0 and math.cos(desk.heading) > 0.8:  # tail first and swung round on the ramp (r63): roll off, straightening up
                    me.do(desk.leave_charger, desk.straighten, desk.x + LOGO_BEHIND - 3)  # parked, x is 3 - LOGO_BEHIND
                if desk.x < 60 and math.cos(desk.heading) < -0.9:  # nose first on his charger: straight back out
                    desk.driver.max_tilt, desk.busy = RAMP_TILT, True
                    me.do(desk.driver.travel, "back", desk.hub[0] - desk.x, lambda: bool(desk.where()), None, SPEED)
                    desk.driver.max_tilt, desk.busy = MAX_TILT, False
                if me.steps:
                    me.take_steps(me.steps)
                if me.barred:
                    desk.busy = True  # no stopping to chat half way
                    me.drag_clear(me.barred)
                    desk.busy = False
                if unsure:
                    desk.onto_the_desk()
                    if plan_turn(desk.x, desk.y, desk.heading, math.atan2(-desk.y, -(desk.x + desk.home_x))) is None:
                        me.do(desk.make_room)
                far = 150 if sure else 200  # from 189 he once read the logo 20 degrees wrong (r102)
                if desk.x > far or plan_turn(desk.x, desk.y, desk.heading, math.pi) is None:  # the logo is hard to read from far off
                    me.do(desk.face_way, math.atan2(-desk.y, -(desk.x + desk.home_x)))
                    me.camera_on()
                    me.look()  # what's in his way
                    me.share()
                    me.do(desk.go_nearer)
                else:
                    me.do(desk.face, math.pi)
                me.do(desk.look if sure else desk.search)
            else:
                if desk.parked and not me.do(me.way_out):
                    return True  # still on his charger, so nothing has gone wrong
                me.do(desk.set_off, True)
            me.ready = True
            me.watch_blocks()
            me.share()  # so he plans round a stack he remembers
            if not at and not orders.plan:
                me.do(me.take_stock)
            me.do(me.obey)
        except GoHome:
            why = "told" if orders.wish == "home" else me.must_go() or "told"
            if desk.parked:  # changed your mind before he had moved
                return True
        end, low, bumps = time.monotonic() + minutes * 60, 0, 0
        while why is None:
            try:
                if not me.do(desk.leg):
                    desk.say("No clear way on, so he's heading home.")
                    why = "time"
                if len(desk.bumps) > bumps:
                    bumps = len(desk.bumps)
                    me.do(me.remark, "bump", "Annoyance")
                me.do(me.spot_blocks)
                me.do(me.idle)
            except GoHome:
                why = "told" if orders.wish == "home" else me.must_go() or "told"
                break
            if 0 < cli.battery_voltage < GO_HOME_BELOW:
                time.sleep(0.3)  # a fair battery reading needs his motors resting. Running, they only make it read lower
            low = low + 1 if 0 < cli.battery_voltage < GO_HOME_BELOW else 0
            if low >= 2:
                why = "tired"
            elif me.must_go() == "dark":
                why = "dark"
            elif time.monotonic() > end or key() == "h":
                why = "time"
        me.going_home, orders.wish = True, None
        me.quiet = me.quiet or why == "dark"  # not a word then
        desk.walls = OPEN_WALLS
        orders.volts = cli.battery_voltage
        desk.say(f"Heading home, battery {orders.volts:.2f} V.")
        if why != "told":
            me.do(me.remark, why, "Tiredness")
        me.do(me.put_aside)
        me.do(me.clear_the_way)
        me.do(desk.dock)
        me.do(me.remark, "home")
        return True
    except StopRun as e:
        cli.stop_all_motors()
        me.stopped = True  # no more turning, not even to look at the owner
        x, y, heading = desk.where()
        orders.stuck = str(e), ((x + REAR) / 10, y / 10, math.degrees(heading)), me.holding
        print(f"Stopped: {e}. Put him back on his charger.", flush=True)
        if feed:
            feed.put(say=f"Stopped: {e}.")
        if "reporting" not in str(e) and not quiet:
            try:
                again = alone and may_try_again()
                if orders.owed and "picked up" not in str(e):  # he was told to do something and it isn't going to happen, so he says so
                    me.quiet_or_say("I couldn't find my charger, so I haven't done that yet." + (" I'll keep looking." if again else ""))
                me.remark("picked up" if "picked up" in str(e) else "tipped" if "tipped over" in str(e) else "trying" if again else "lost", "Sadness")
            except listen.Interrupted:
                pass
        return False
    finally:
        for _ in range(3):
            cli.stop_all_motors()
            time.sleep(0.1)
        link.back(how_in)
        night.close()
        me.attention.close()
        cli.eyes = None
        me.eyes.close()
        me.screen.close()
        cli.enable_camera(False)
        cli.clear_screen()
        cli.set_backpack_lights_off()
        me.sounds.cleanup()
        if me.watcher:
            me.watcher.close()
            print(f"He checked {me.watcher.pictures} pictures for blocks while moving about, and saw one in "
                  f"{me.watcher.sightings}.", flush=True)
        me.finder.close()
        x, y, heading = desk.where()  # in the form --at takes, so a run that stopped early can be carried on
        print(f"Place: {(x + 45) / 10:.1f} {y / 10:.1f} {math.degrees(heading):.0f} {'parked' if on_charger(cli) else 'out'}"
              + (f" holding {me.holding}" if me.holding else ""), flush=True)
        battery_log.set()
        print(f"Battery: {cli.battery_voltage:.2f} V", flush=True)


# Stops after which he still knows roughly where he is, so he may try to park again when nobody may be there. Never after an edge, a tilt, being
# picked up, bumping into things or losing touch with him.
TRY_AGAIN = ("can't find the logo", "isn't room to turn", "doesn't fit where he should be", "cut short (fence)", "while looking for the logo", "couldn't get lined up",
             "couldn't get back in front", "can't see the logo", "lost sight of the logo", "closer look", "couldn't get onto")
RESCUES = 2


def note(state: str, why: str = "") -> None:
    """Keep STATE_FILE right: home, out, stuck or no contact, since when, and why. Written only when it changes."""
    try:
        old = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    if (old.get("state"), old.get("why")) != (state, why):
        now = {"state": state, "why": why, "since": time.strftime("%Y-%m-%d %H:%M:%S")}
        stuck = [now["since"], why] if state == "stuck" else old.get("stuck")  # the last time he was, for "what have you been up to?"
        try:
            STATE_FILE.write_text(json.dumps({**now, "stuck": stuck}), encoding="utf-8")
        except OSError as e:
            print(f"(couldn't note how he is: {e})", flush=True)


def may_try_again() -> bool:
    return bool(orders.stuck) and any(reason in orders.stuck[0] for reason in TRY_AGAIN)


def rescue(brain, args, feed) -> bool:
    """With --all-day, after a run that stopped away from his charger: from where he thinks he is, find the logo and park. True if he's home."""
    for go in range(RESCUES):
        if not may_try_again():
            return False
        reason, place, holding = orders.stuck
        print(f"Nobody may be there, so he's trying to get home by himself, {go + 1} of {RESCUES}.", flush=True)
        time.sleep(15)
        again = argparse.Namespace(**vars(args))
        again.at, again.holding, again.sure, again.unsure = place, holding, False, True
        orders.wish, orders.plan = None, [{"do": "home"}]
        if outing(brain, again, feed):
            return True
    return False


def outing(brain, args, feed) -> bool:
    if not on_cozmo_network():
        print("FAIL: this PC is not on Cozmo's Wi-Fi.")
        return False
    try:
        with talking_lock(wait=10), robot(allow_wheels=True) as cli:
            time.sleep(0.5)
            return roam(cli, brain, feed, args.minutes, args.quiet, args.at, args.holding, args.sure, args.may_fall, getattr(args, "unsure", False), args.all_day)
    except OSError:
        print("FAIL: Cozmo is busy with another script.")
    except pycozmo.exception.PyCozmoException as e:
        print(f"FAIL: {e}")
    return False


def notice_charger(cli) -> None:
    """While he waits after a run that went wrong, notice when he has been put back on his charger."""
    def check(client, *_) -> None:
        if orders.where == "lost" and (on_charger(client) or client.battery_voltage > 4.3):
            orders.where = "home"
            listen.doing = "You are resting on your charger."
            print("He's back on his charger.", flush=True)
            note("home")

    cli.add_handler(pycozmo.event.EvtRobotStateUpdated, check)


LEVEL = math.radians(7)  # --nudge: tilted more than this afterwards, he isn't off it
DARK_S = 40  # with --all-day, the room dark for this long sends him home
FULL_V, FULL_S = 4.6, 25 * 60  # charged: this voltage on his charger and LEAST_S on it, or this long
LEAST_S = 15 * 60  # he read 4.6 V after 3 and 8 minutes and was 75% full at most
LOOK_EVERY_S = 20  # how often he checks the light, when it matters
OFF_S = 20  # not feeling his charger for this long, he isn't on it. Its signal flickers when he is full, but his voltage stays high


def parked_for() -> float:
    """Seconds he had been on his charger already when this program took over, going by STATE_FILE."""
    try:
        was = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        gone = time.time() - time.mktime(time.strptime(was["since"], "%Y-%m-%d %H:%M:%S"))
        return gone if was["state"] == "home" and 0 < gone < 6 * 3600 else 0.0
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0


def how_in() -> dict:
    """How he is while he isn't out, for the phone app, with what he knew of the desk when he was last out."""
    return {**{k: v for k, v in link.last.items() if k not in ("doing", "volts")}, "where": orders.where, **people()}


def from_app(text: str) -> str | None:
    """What was typed in the app, if it's about his own alarms, timers, focus sessions, quiet time or reminders: the same fixed rules as when it's said aloud."""
    text = listen.jarvis_several.without_manners(text)
    told = listen.study.hear(text) or listen.rest.hear(text)
    if told:
        if told[0] == "rest" and orders.where == "out":
            HOME_FILE.touch()  # as if he'd been told to go home
        return listen.good_night(told[1])
    return listen.jarvis_several.hear(text, listen.one_of) or listen.repeats.hear(text) or listen.alarms.before(text, listen.events, listen.timers) or listen.when.hear(text, listen.on_phone()) or listen.when.listed(text, listen.timers.waiting, listen.repeats.reminders()) or listen.alarms.hear(text) or listen.timers.hear(text)


def kept_for_app() -> dict:
    """What he has been asked to do later, for the app."""
    study, rest = listen.study, listen.rest
    return {"timers": [{"at": at, "what": what} for at, what in list(listen.timers.waiting)], "alarms": list(listen.alarms.waiting),
            "when": [{"at": i["at"], "words": f"{i['link']} {i['what']}", "kind": i["kind"], "said": SAID[i["kind"]]} for i in listen.when.show()],
            "repeats": [{"at": crc32(words.encode()), "words": words} for i in listen.repeats.items if (words := listen.repeats.told(i))],
            "focus": {"kind": study.plan[0][0], "until": study.plan[0][1], "rounds": sum(k == "work" for k, _ in study.plan), "what": study.what} if study.on else None,
            "quiet": {"kind": rest.kind, "until": rest.until} if rest.kind and not study.on else None, "ringing": bool(listen.alarms.ringing or listen.timers.ringing)}


def drop_for_app(kind: str, at: float) -> bool:
    """Take one off. False if it wasn't there."""
    if kind == "when":
        there = any(abs(i["at"] - at) < 0.01 for i in listen.when.show())
        listen.when.drop(at)
        return there
    if kind == "repeat":
        return listen.repeats.drop(lambda i: crc32(listen.repeats.told(i).encode()) == at)
    if kind == "ringing":
        listen.alarms.answered()
        listen.timers.answered()
        return True
    mine = {"timer": listen.timers, "alarm": listen.alarms}[kind]
    time_of = (lambda w: w) if kind == "alarm" else (lambda w: w[0])
    with mine.lock:
        left = [w for w in mine.waiting if abs(time_of(w) - at) >= 0.01]
        gone, mine.waiting = len(left) < len(mine.waiting), left
        mine.save()
    return gone


def people() -> dict:
    """Who he knows to be about, for the app's map. He can tell a face from no face, never whose it is, and only its direction, not how far off."""
    return {"you": [round(v / 10) for v in seat], "face": link.face, "phone": listen.jarvis_home.ready().here}


def how_out(cli, desk, me) -> dict:
    """Everything he knows of the desk, for the app's map. blocks: number, cm out, cm right, how it is turned, and when he last saw it."""
    x, y, heading = desk.x, desk.y, desk.heading
    clock = time.time() - time.monotonic()
    return {"where": orders.where, "out": round((x + REAR) / 10, 1), "right": round(y / 10, 1), "facing": round(math.degrees(heading)), "ready": me.ready and not orders.finding(),
            "holding": me.holding, "doing": "staying" if orders.wish == "stay" else "busy" if link.mine else "", "volts": round(cli.battery_voltage, 2),
            **people(), "stacked": me.stacked, "loose": [round((me.maybe_loose[0] + REAR) / 10, 1), round(me.maybe_loose[1] / 10, 1)] if me.maybe_loose else None,
            "blocks": [[n, *(round(v / 10, 1) for v in (b.middle()[0] + REAR, b.middle()[1])), round(math.degrees(b.way)), round(clock + when)]
                       for n, (b, when) in list(me.known.items()) if n != me.holding]}


def with_him() -> bool:
    """Whether the owner is in the room and may be spoken to: their phone is near, or they have just spoken to him. Never while he's asleep."""
    home = listen.jarvis_home.ready()
    asleep = link.asleep and orders.where == "home"
    return not asleep and not listen.hushed() and not os.environ.get("JARVIS_QUIETLY") and (home.near() or not home.out() and time.time() - listen.spoken_to < 600)


def may_be_in_bed() -> bool:
    """Whether a dark room late at night can mean the owner is asleep: not while their phone is out of range, nor once it has come off its charger that morning."""
    return not listen.jarvis_home.ready().out() and not (time.localtime().tm_hour < 12 and listen.jarvis_home.up())


def home_loop(cli, brain, all_day: bool, stay_in: bool = False) -> bool:
    """On his charger, holding the connection so he answers at once. True when it's time to go out, False to finish.

    His wheels are locked: robot() stops them. Resting, he only speaks when spoken to, or when a timer goes off.
    """
    ears = brain[0]
    heard, since = [time.monotonic()], time.monotonic() - parked_for()
    cli.add_handler(pycozmo.event.EvtRobotStateUpdated, lambda *_: heard.__setitem__(0, time.monotonic()))
    notice_charger(cli)
    link.attach(cli)
    light, next_look, bright, seen = Light(cli), time.monotonic() + 3, 0, None
    was_resting, dozing, sleeping, next_word = listen.rest.resting(), False, Sleeping(cli), time.monotonic() + 30
    felt = time.monotonic()  # when he last felt his charger
    screen = Screen(cli, lambda: listen.on_show(resting=dozing) or sleeping.awake() if dozing or not on_charger(cli) else listen.on_show()
                    or (f"{time.localtime().tm_hour}:{time.localtime().tm_min:02d}", round(full(cli.battery_voltage), 1), "", 0, True))  # the time, and how full he is
    listen.loading.rest = cli.clear_screen
    listen.jarvis_home.ready().may_look = lambda: orders.where == "home" and getattr(ears, "over_him", None) is None  # not while he talks
    while True:
        if on_charger(cli) or cli.battery_voltage > 4.3:
            if time.monotonic() - felt > OFF_S:
                since = time.monotonic()  # the time he was off it doesn't count as charging (out again after 3 minutes)
            felt = time.monotonic()
        elif orders.where == "home" and time.monotonic() - felt > OFF_S:
            # Lifted off, or this program started while he was out on the desk. Told to come out, he'd have driven off as if he were parked.
            orders.where, listen.doing = "lost", "You are waiting to be put back on your charger."
            print("He isn't on his charger, so he won't drive until he's back on it.", flush=True)
            note("stuck", "he isn't on his charger")
        dozing = link.asleep = asleep(on_charger(cli), seen, listen.rest.resting(), dozing)
        sleeping.on() if dozing and not listen.on_show(resting=True) else sleeping.off()
        pressed = key()
        if pressed == "\r":
            listen.rest.end()
            return True
        if pressed in ("q", "\x03") or STOP_FILE.exists():
            return False
        if time.monotonic() - heard[0] > 10:
            raise ConnectionError("he stopped reporting")
        if time.monotonic() > next_word:
            next_word = time.monotonic() + 600
            print(f"{time.strftime('%H:%M')} {cli.battery_voltage:.2f} V, {'on' if on_charger(cli) else 'OFF'} his charger, "
                  f"{f'light {seen[0]:.0f}' if seen else 'no look at the light yet'}", flush=True)
        resting = listen.rest.resting()
        if was_resting and not resting and orders.where == "home":
            if not stay_in and (seen is None or seen[0] > LIGHT) and not listen.hushed():  # "stay quiet till 8", said the night before
                return True
            print("His quiet time is over, but he stays in.", flush=True)
        was_resting, text = resting, None
        if link.waiting():
            link.give(orders)
            if orders.wish == "out":
                return True
        link.keep(cli)
        try:
            text = listen.due_now()
            if text:
                sleeping.wake()
                link.pause(cli)
                listen.say(cli, ears, text)
                cli.set_backpack_lights_off()
                ears.flush()
                if listen.asks(text, brain[3]):
                    listen.converse(cli, *brain, follow_up=True)
                    ears.flush()
                    if orders.wish == "out":
                        return True
                    was_resting = listen.rest.resting()
                    heard[0] = time.monotonic()
            elif listen.rest.kind != "quiet" and cozmo_morning.wanted():  # told to be quiet till ten, he is
                sleeping.off()
                listen.rest.end()
                was_resting = False
                if orders.where == "home" and seen and seen[0] > LIGHT and cli.battery_voltage > GO_HOME_BELOW:
                    orders.plan = [{"do": "morning"}] + [{"do": "home"}] * stay_in  # the owner asked for this trip, so also when he's told to stay in
                    return True
                cozmo_morning.from_charger(cli, ears)  # too dark to drive
                cli.set_backpack_lights_off()
                ears.flush()
                heard[0] = time.monotonic()
            elif ears.wake_waiting(listen.WAKE_THRESHOLD):
                sleeping.wake()
                link.pause(cli)
                listen.converse(cli, *brain)
                ears.flush()
                if orders.wish == "out":
                    return True
                was_resting = listen.rest.resting()
                heard[0] = time.monotonic()
        except listen.Interrupted:  # he was called while he read out a timer
            listen.converse(cli, *brain)
            ears.flush()
            if orders.wish == "out":
                return True
            heard[0] = time.monotonic()
        except (OSError, pycozmo.exception.PyCozmoException):
            if text:
                listen.unsaid(text)
            raise
        if time.monotonic() > next_look:
            next_look = time.monotonic() + (LOOK_EVERY_S if listen.rest.kind == "night" or all_day else 60)
            seen = light.look()
            if seen:
                bright = bright + 1 if seen[0] > LIGHT else 0
                listen.lit = seen[0] > LIGHT
                if seen[0] < DARK:  # said in the small hours, "good night" still counted as somebody being up when the sun rose
                    listen.spoken_to = 0.0
                if listen.rest.see(*seen, here=may_be_in_bed()):
                    print("It's light, so the night is over.", flush=True)
                    if orders.where == "home" and not stay_in and not listen.hushed():
                        return True
                    was_resting = False
        charged = on_charger(cli) and time.monotonic() - since > (LEAST_S if cli.battery_voltage >= FULL_V else FULL_S)
        # His motors alone are loud enough to wake somebody, so in the morning he waits until somebody has spoken to him, or 3 pm
        if all_day and not stay_in and not resting and orders.where == "home" and charged and bright >= 3 and time.localtime().tm_hour >= EARLIEST and not listen.hushed():
            print("Charged, and the light's on, so out he goes.", flush=True)
            return True
        time.sleep(0.03)


def at_home(brain, home: bool, all_day: bool = False, stay_in: bool = False) -> bool:
    """Not driving: answer questions, keep timers, and rest when told to. True when he should go out again."""
    ears = brain[0]
    listen.doing = "You are resting on your charger. " if home else "You are waiting to be put back on your charger."
    orders.where, orders.wish, orders.plan = "home" if home else "lost", None, None
    orders.place = "Cozmo is parked on his charger." if home else "Cozmo is waiting by his charger."
    print('\nStill listening for "Jarvis". Press Enter to send him out again (stay beside him), or Q to finish.', flush=True)
    while key():
        pass  # keys pressed while he was out don't count
    ears.flush()
    gone, why = None, orders.stuck[0] if orders.stuck else "he stopped away from his charger"
    while True:
        try:
            if not on_cozmo_network():
                raise ConnectionError("this PC isn't on his Wi-Fi")
            with talking_lock(wait=5), robot() as cli:
                time.sleep(0.5)
                note("home" if orders.where == "home" else "stuck", "" if orders.where == "home" else why)
                gone = None
                go = home_loop(cli, brain, all_day, stay_in)
                if go:
                    listen.alarms.bed = None  # sent out by somebody, so they are up: by himself he doesn't go while they sleep
                return go
        except (OSError, pycozmo.exception.PyCozmoException) as e:
            print(f"Lost touch with him: {e}. Trying again.", flush=True)
            gone = gone or time.monotonic()
            if time.monotonic() - gone > 120:  # a short gap sorts itself out
                note("no contact", str(e))
        end = time.monotonic() + 15
        while time.monotonic() < end:
            pressed = key()
            if pressed == "\r":
                return True
            if pressed in ("q", "\x03") or STOP_FILE.exists():
                return False
            ears.wake_waiting(listen.WAKE_THRESHOLD)  # nothing to answer with, but the mic mustn't fill up
            time.sleep(0.1)


def wait_at_home(brain, home: bool) -> bool:
    """The older way, connecting only when he's called. at_home() has taken its place."""
    ears = brain[0]
    listen.doing = "You are resting on your charger. " if home else "You are waiting to be put back on your charger."
    if not home:
        print("Off his charger he switches himself off after a few minutes.")
    orders.where, orders.wish, orders.plan = "home" if home else "lost", None, None
    orders.place = "Cozmo is parked on his charger." if home else "Cozmo is waiting by his charger."
    print('\nStill listening for "Jarvis". Press Enter to send him out again (stay beside him), or Q to finish.', flush=True)
    while key():
        pass  # keys pressed while he was out don't count
    ears.flush()
    while True:
        pressed = key()
        if pressed == "\r":
            return True
        if pressed in ("q", "\x03"):
            return False
        listen.tell_due(ears)
        if ears.wake_waiting(listen.WAKE_THRESHOLD):
            listen.answer_call(*brain)
            if orders.wish == "out":
                return True
        time.sleep(0.03)


class Clock:
    """Puts the time since the start in front of each line he prints, to show what takes long."""

    def __init__(self, out):
        self.out, self.start, self.fresh = out, time.monotonic(), True
        self.last = self.start  # when he last printed anything

    def write(self, text: str) -> int:
        self.last = time.monotonic()
        for line in text.splitlines(keepends=True):
            if self.fresh and line.strip():
                minutes, seconds = divmod(int(time.monotonic() - self.start), 60)
                self.out.write(f"{minutes:02d}:{seconds:02d} ")
            self.out.write(line)
            self.fresh = line.endswith("\n")
        return len(text)

    def flush(self) -> None:
        self.out.flush()


def watch_silence(clock: Clock, main_thread: int, after: float = 30.0) -> None:
    """Print where the program is when nothing has been printed for a while. In r84 he sat for 4 minutes and nothing showed why."""
    while True:
        time.sleep(5)
        if time.monotonic() - clock.last > after:
            frame, where = sys._current_frames().get(main_thread), []
            while frame:
                where.append(f"{os.path.basename(frame.f_code.co_filename)}:{frame.f_lineno} {frame.f_code.co_name}")
                frame = frame.f_back
            print(f"  (quiet for {after:.0f} s, at " + " < ".join(where[:9]) + ")", flush=True)


def go_first() -> None:
    """Ask Windows to run this before other programs. With the computer flat out on something else, this was held up in the
    middle of a 1 degree turn and he went round 65 (r84)."""
    if os.name == "nt":
        ctypes.windll.kernel32.SetPriorityClass(ctypes.c_void_p(-1), 0x80)  # high, not real time


def take_over():
    """Ends the program that has him now, once he's on his charger, and takes its place. As long as that needs: he may be out, on his way back."""
    told = False
    while True:
        single = socket.socket()
        try:
            single.bind(("127.0.0.1", listen.LISTENER_PORT))
            return single
        except OSError:
            single.close()
        STOP_FILE.touch()
        if not told:
            print("Something else is running him. It ends once he's on his charger, then I start.", flush=True)
            told = True
        time.sleep(1)


def main() -> int:
    go_first()
    parser = argparse.ArgumentParser()
    parser.add_argument("--watching", action="store_true", help="someone is beside him with a hand ready")
    parser.add_argument("--minutes", type=float, default=20, help="go home after this long even if his battery is fine")
    parser.add_argument("--quiet", action="store_true", help="no remarks of his own; he still answers")
    parser.add_argument("--do", metavar="MOVES", help='start with these moves, e.g. \'[{"do":"stack"},{"do":"home"}]\'')
    parser.add_argument("--at", type=float, nargs=3, metavar=("OUT", "RIGHT", "FACING"),
                        help="he is off his charger, about here: cm out, cm right, degrees (0 faces you, 180 the charger)")
    parser.add_argument("--may-fall", type=int, nargs="+", default=(), choices=(1, 2, 3),
                        help="blocks he may risk pushing off the desk, when the owner has said so")
    parser.add_argument("--holding", type=int, choices=(1, 2, 3), help="with --at: he already has this block on his lift")
    parser.add_argument("--sure", action="store_true", help="with --at: that is right, so don't wait to see the logo first (a block hides it)")
    parser.add_argument("--blocks", type=int, nargs="+", choices=(1, 2, 3), help="which blocks are on the desk, so he can't take one for another")
    parser.add_argument("--practice", help="practise with his blocks, then go home: 'all', or exercises split by commas")
    parser.add_argument("--profile", action="store_true", help="print where his time went at the end")
    parser.add_argument("--no-curves", action="store_true", help="stop for every turn, as he used to")
    parser.add_argument("--pace", type=float, choices=cozmo_desk.PACES, help="always this times his old speed, instead of finding the best one himself")
    parser.add_argument("--wait", action="store_true", help="start on his charger and only come out when told")
    parser.add_argument("--stay-in", action="store_true", help="with --wait: he only leaves his charger when he is told to, not by himself when it gets light")
    parser.add_argument("--all-day", action="store_true", help="go out again by himself whenever he has charged, while the room is lit")
    parser.add_argument("--take-over", action="store_true", help="if he is already being run, wait until he is on his charger, end that and carry on from there")
    parser.add_argument("--awake", action="store_true", help="the owner is up: end the night's rest, and he needn't be spoken to before he makes a sound")
    parser.add_argument("--no-map", action="store_true", help="don't open the map window")
    parser.add_argument("--once", action="store_true", help="finish after this outing instead of waiting for Enter")
    parser.add_argument("--nudge", type=float, default=0.0, metavar="MM", help="with --at: he backed on to something, so go this far forward first, slowly. Below 0: he drove on to it, so back")
    parser.add_argument("--unsure", action="store_true", help="with --at: he may be a few cm from there, so he gets clear and finds the logo first, as in a rescue")
    parser.add_argument("--steps", metavar="STEPS", help='with --at: only these, then stop. [["go", out, right], ["face", degrees], ["back", cm], ["push", cm], ["inch", degrees, cm], ["bring_in", block], ["roll", block]]')
    parser.add_argument("--barred", type=int, default=0, metavar="MM", help="with --at: a block is right in front of him, between him and his charger. Back off this far, then drag it out")
    parser.add_argument("--flat", action="store_true", help="battery test: don't go home when low, carry on until he switches himself off (someone must put him back)")
    parser.add_argument("--hooked", action="store_true", help="with --at: his lift is caught on a block, so lift it and back off first")
    args = parser.parse_args()
    if args.awake:
        listen.rest.end()
        listen.spoken_to = time.time()
    Character.hooked, Character.nudge, Character.barred, Character.steps = args.hooked, args.nudge, args.barred, args.steps and json.loads(args.steps)
    if args.blocks:
        Character.out_now = tuple(args.blocks)
    cozmo_desk.CURVES = not args.no_curves
    if args.pace:
        cozmo_desk.PACES, cozmo_desk.PACE_WORTH = (args.pace,), (1.0,)
    first = None
    if args.do:
        first = orders_check('{"moves":%s,"say":""}' % args.do, extra=("put_aside", "lift_pair", "pyramid", "morning", "feel_right", "see_corners", "feel_drift"))
    if args.practice:  # only from the command line, never by voice
        first = {"moves": [*(first["moves"] if first else ()), {"do": "practice", "what": args.practice}, {"do": "home"}], "say": ""}
    if args.do or args.practice:
        if not first:
            print("Those moves don't make sense.")
            return 2
    global GO_HOME_BELOW, STOP_BELOW, MAX_MINUTES
    if args.all_day:  # nobody may be there to pick him up, and in r183 it took him 6 minutes to park
        GO_HOME_BELOW = HOME_EARLY
    if args.flat:  # the owner asked. He protects his own battery by switching off; 3.0 V is only a backstop
        GO_HOME_BELOW, STOP_BELOW, MAX_MINUTES = 0.0, 3.0, 240
    args.minutes = max(0.0, min(args.minutes, MAX_MINUTES))
    if not args.watching:
        print("Not driving. Stand beside him, then add --watching.")
        return 2
    if args.profile:
        cozmo_profile.start()
    faulthandler.enable()  # says where, if it ever crashes outright again (r95)
    sys.stdout = Clock(sys.stdout)
    threading.Thread(target=watch_silence, args=(sys.stdout, threading.get_ident()), daemon=True).start()
    cozmo_log.start()  # after Clock, which passes answers on in pieces
    single = take_over() if args.take_over else listen.only_listener()
    if single is None:
        return 3
    STOP_FILE.unlink(missing_ok=True)  # only now: until then it may be there for the one that was running
    print("Waking up...", flush=True)
    claude = listen.find_claude()
    wake, whisper = listen.load_models()
    audio = queue.Queue()
    stream = listen.open_mic(audio)
    if stream is None:
        return 1
    brain = (listen.Ears(wake, audio, listen.mic_blocks(audio)), whisper, claude, deque(maxlen=8), deque())
    brain[0].words = whisper
    listen.on_connect = notice_charger
    listen.on_command, listen.think_order, listen.take_order = orders.hear, orders.think, orders.take
    listen.warm_more = [orders.ai.ready]
    link.state, link.resting = how_in, listen.rest.resting
    link.desk = {"fence": [[x / 10, y / 10] for x, y in FENCE], "front": FRONT_EDGE / 10, "right": RIGHT_EDGE / 10, "monitor": [MONITOR_OUT / 10, -MONITOR_LEFT / 10],
                 "pad": -MOUSE_PAD_LEFT / 10}
    link.short, link.claude, link.place = find_order, claude, lambda: orders.place() if callable(orders.place) else orders.place
    link.own, link.kept, link.drop = from_app, kept_for_app, drop_for_app
    link.near = with_him
    listen.from_app, listen.unheard = link.to_say, link.silent
    jarvis_link.start()
    feed = None
    waiting = args.wait or listen.rest.resting()  # told good night before the program was restarted: then he stays put
    try:
        if waiting and not first and not at_home(brain, True, args.all_day, args.stay_in):
            return 0
        while True:
            if not args.no_map and (feed is None or feed.window.poll() is not None):
                feed = MapFeed()
            if feed:
                feed.put(layout={"fence": FENCE, "front_edge": FRONT_EDGE, "right_edge": RIGHT_EDGE,
                             "monitor": (MONITOR_OUT, -MONITOR_LEFT), "mouse_pad": -MOUSE_PAD_LEFT,
                             "rear": REAR, "nose": NOSE, "half_width": HALF_WIDTH})
            if first:
                orders.plan, first = first["moves"], None
            note("out")
            home = outing(brain, args, feed) or args.all_day and rescue(brain, args, feed)
            args.at = args.holding = None  # they were for the first time out. After that he starts from his charger
            if args.profile:
                print(cozmo_profile.report(), flush=True)
            if args.once:
                return 0 if home else 1
            if home and orders.owed and time.monotonic() - orders.owed[0] < OWED_S and orders.volts > OWED_V:
                print("  he knows where he is again, so he's off to do what he was told", flush=True)
                first, orders.owed = {"moves": orders.owed[1]}, None
                continue
            orders.owed = None
            if not at_home(brain, home, args.all_day, args.stay_in):
                return 0
    except KeyboardInterrupt:
        print("Stopped by you.")
        return 0
    finally:
        stream.close()


if __name__ == "__main__":
    sys.exit(main())
