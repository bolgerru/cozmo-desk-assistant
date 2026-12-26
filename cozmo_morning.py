"""When the owner gets up: he drives to the front edge of the desk, looks towards the bed and reads out the morning message (the owner asked).

Part of cozmo_alive.py, not a script. Their phone coming off its charger is what tells him (jarvis_home.py). The message is jarvis_day.py's: the weather, today's
calendar and the to-do list, never messages or emails. In a dark room he can't see to drive, so he reads it from his charger, where he faces the room anyway.
"""

import math
import threading
import time

import pycozmo

import cozmo_listen as listen
import jarvis_day
import jarvis_home
from jarvis_calendar import Coming
from jarvis_when import aloud

SPOT = 325.0, 20.0  # near the front edge, his nose about 6 cm from it by the map, which can be a few cm out
ALONG = 325, 310, 295  # how far out he may stand. Rather a little further along the edge than short of it
BED = 30  # degrees to his left of straight out: "straight out and to his left" (the owner)
TILL = 17  # the hour after which it's no longer a morning, however long they slept


def wanted() -> bool:
    """True once when they have just got up and should hear the day: every time after a proper sleep, and otherwise the first time that day."""
    if not jarvis_home.just_up():
        return False
    print("The phone came off its charger, so the owner is up.", flush=True)
    listen.spoken_to = time.time()  # so he needn't be spoken to first, and may be out for a bit even if it's dim
    return time.localtime().tm_hour < TILL and (jarvis_home.slept() or not jarvis_day.greeted())


def edge_spot(desk) -> tuple[float, float]:
    """The best place along the front edge that he can get to, from here or by way of the hub: a block may well stand on the usual one.
    Never far to the right: that edge is nearer than his map has it (felt at 13 cm)."""
    x, y, heading = desk.where()
    starts = (x, y, heading), (*desk.hub, math.atan2(desk.hub[1] - y, desk.hub[0] - x))
    spots = sorted(((sx, sy) for sx in ALONG for sy in range(-200, 41, 20)), key=lambda s: abs(s[1] - SPOT[1]) + 4 * (SPOT[0] - s[0]))
    return next((s for s in spots if any(desk.reachable(*start, *s) for start in starts)), SPOT)


class Message:
    """The words, looked up while he drives there, so nobody waits."""

    def __init__(self):
        self.text, self.remind = "", []
        self.thread = threading.Thread(target=self.look, daemon=True)
        self.thread.start()

    def look(self) -> None:
        hello = "Good morning." if time.localtime().tm_hour < 12 else "Good afternoon."
        try:
            if listen.events is None:
                listen.events = Coming(listen.find_claude)
            listen.events.fresh(wait=20)
            listen.when.arm("up")
            self.remind = listen.when.due("up")
            self.text = f"{hello} {jarvis_day.day(listen.events, listen.notes, reminders=' '.join(s for s in (aloud(self.remind), listen.alarms.still()) if s))}"
        except Exception as e:
            print(f"(morning: {type(e).__name__} {e})", flush=True)
            self.text = hello

    def words(self) -> str:
        self.thread.join(25)
        return self.text or "Good morning."


def done(message: Message) -> None:
    listen.when.said(message.remind)
    if time.localtime().tm_hour >= jarvis_home.EARLY:  # a try-out late at night isn't that day's message
        jarvis_day.told()


def from_charger(cli, ears) -> None:
    message = Message()
    text = message.words()
    cli.set_head_angle(math.radians(34), max_speed=3.0)
    try:
        listen.say(cli, ears, text)
    except (OSError, pycozmo.exception.PyCozmoException):
        jarvis_home.acted_on = 0.0  # he lost touch, so again once he's back
        raise
    finally:
        cli.set_head_angle(0.0, max_speed=3.0)
    done(message)


class Morning:
    """Mixed into Character in cozmo_alive.py."""

    def do_morning(self) -> None:
        message = Message()
        shift, self.desk.shift = self.desk.shift, None  # he moves no blocks for this: they may stand where the owner wants them
        try:
            for _ in range(3):  # a block he only sees on the way stops him, and then he knows to go beside it
                self.go_near(*edge_spot(self.desk))
                if self.desk.where()[0] >= ALONG[-1] - 10:
                    break
        finally:
            self.desk.shift = shift
        self.desk.face_way(math.radians(BED))
        self.face("Happiness")
        self.head(34, 0.4)
        with self.watching():  # if he finds their face over there, he turns to it
            listen.say(self.cli, self.ears, message.words())
        done(message)
        self.settle()
