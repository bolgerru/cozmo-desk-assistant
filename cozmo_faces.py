"""Cozmo's eyes, moving: one expression turns into the next, he blinks, and his eyes go the way he's turning (the owner asked for expressions).

Before this each expression was a still picture that jumped to the next, with the eyes sliding down the screen when their lids closed. Grown-up rather than cute: small, quick
changes, nothing bouncing. Eyes is for cozmo_alive.py while he's out on the desk. still() and mood_of() are for his face while he answers, which keeps still, as
new pictures beside his voice can break it up. No wheels, head or lift.
Look at them without him:  .venv\\Scripts\\python.exe cozmo_faces.py     (writes camera_log/faces.png)
"""

import random
import re
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

WIDE, HIGH = 128, 64  # as it looks. Only every other row is sent
MIDDLES = (38.0, 90.0)  # of his eyes as you look at him: the first one is his right eye
FRAME_S = 0.04
CHANGE_S, SHUT_S, OPEN_S, GLANCE_S = 0.24, 0.08, 0.14, 0.09
BLINK_S, GLANCES_S, STAY_S = (2.5, 6.5), (4.0, 10.0), (0.5, 1.6)  # how long between blinks and between glances, and how long a glance lasts
TURN_MM_S = 25.0  # his treads this different in speed is turning, and his eyes lead the way

# Each eye: right and down from its place, wide, high, how much the top lid covers, how much lower it is at the nose than at the outside (all in dots), the same
# for the bottom lid, and how much that one bulges up
KEYS = "dx", "dy", "wide", "high", "top", "tilt", "low", "lift", "bulge"
PLAIN = dict(dx=0.0, dy=0.0, wide=23.0, high=32.0, top=0.0, tilt=0.0, low=0.0, lift=0.0, bulge=0.0)
FACES = {  # what both eyes do, then what only the first does, then the second
    "Neutral": ({}, {}, {}),
    "Attentive": (dict(wide=26, high=39, dy=-1), {}, {}),  # called, or looking about
    "Pleased": (dict(wide=26, high=31, dy=-2, low=5, bulge=7), {}, {}),
    "Curious": (dict(wide=25, high=36), dict(top=9, high=33, dy=1), dict(dy=-3)),
    "Doubtful": (dict(wide=25), dict(top=13, tilt=3), dict(high=36, dy=-2, top=3, tilt=4)),
    "Unsure": (dict(wide=24, high=33), dict(top=5, tilt=-7), dict(top=11, tilt=-4, low=3)),
    "Concerned": (dict(wide=24, high=33, top=6, tilt=-10, dy=1), {}, {}),
    "Determined": (dict(wide=26, high=33, top=9, tilt=11, low=3), {}, {}),
    "Annoyed": (dict(wide=25, high=30, top=11, tilt=7, low=4), {}, {}),
    "Focused": (dict(wide=26, high=30, top=7, low=7), {}, {}),
    "Thinking": (dict(dx=7, dy=-7, high=30, top=3), dict(top=8), {}),
    "Bored": (dict(wide=25, high=31, top=14, dy=1), {}, {}),
    "Tired": (dict(wide=25, high=30, top=16, tilt=-5, low=3, dy=3), {}, {}),
    "Asleep": (dict(wide=26, high=4, dy=5), {}, {}),
}
# The names the older code uses
SAME = {"Surprise": "Attentive", "Happiness": "Pleased", "Excitement": "Pleased", "Skepticism": "Doubtful", "Confusion": "Unsure", "Anger": "Determined", "Annoyance": "Annoyed", "Boredom": "Bored", "Tiredness": "Tired",
        "Sadness": "Concerned"}


def pose(name: str) -> np.ndarray:
    """2 eyes by KEYS. Any name he doesn't know is Neutral."""
    both, *own = FACES.get(SAME.get(name, name), FACES["Neutral"])
    return np.array([[(PLAIN | both | mine)[key] for key in KEYS] for mine in own], float)


def picture(eyes: np.ndarray, shut: float = 0.0, look: tuple[float, float] = (0.0, 0.0)) -> Image.Image:
    """eyes: from pose(). shut: 1 is closed, for a blink. look: where to, in dots."""
    down, across = np.mgrid[0:HIGH, 0:WIDE].astype(float) + 0.5
    seen = np.zeros((HIGH, WIDE), bool)
    for middle, nose, (dx, dy, wide, high, top, tilt, low, lift, bulge) in zip(MIDDLES, (1, -1), eyes):
        x, y = across - middle - dx - look[0], down - HIGH / 2 - dy - look[1]
        half, tall = wide / 2, high / 2
        out = np.clip(x / half, -1, 1) * nose  # 1 at the nose, -1 on the outside
        round_ = min(8.0, half, tall)  # its corners
        a, b = np.maximum(np.abs(x) - half + round_, 0), np.maximum(np.abs(y) - tall + round_, 0)
        eye = (np.abs(x) <= half) & (np.abs(y) <= tall) & (a * a + b * b <= round_ * round_)
        above = -tall + top + tilt * (out + 1) / 2 if tilt > 0 else -tall + top - tilt * (1 - out) / 2  # lids only ever cover: the lower end is the lower one
        below = tall - low - lift * (out + 1) / 2 - bulge * (1 - out ** 2)
        if shut:  # both lids meet a little under the middle
            meet = min(tall - 2, 5.0)
            above, below = above + (meet - 2 - above) * shut, below + (meet + 2 - below) * shut
            above, below = np.minimum(above, below - 2.5), below
        seen |= eye & (y >= above) & (y <= below)
    return Image.fromarray(seen[::2] | seen[1::2])


@lru_cache(maxsize=32)
def still(name: str) -> Image.Image:
    return picture(pose(name))


MOODS = (
    ("Tired", r"\W*(okay, )?(good night|sleep well)\b"),
    ("Doubtful", r"\W*(better not|you can't divide|that isn't in|there isn't that much)\b"),
    ("Unsure", r"\W*(which (one|do you mean)|i didn't get|i (don't|do not) (know|think)|i'm not sure)\b"),
    ("Concerned", r"\W*(sorry|i('m| am) sorry|unfortunately|i (missed|lost)|i (could ?n[o']t|couldn't|can't|cannot|didn't get|did not get)|that didn't|it didn't|something went wrong)\b|.*\b(i'm stuck|needs? a hand|put me back|didn't work)\b"),
    ("Thinking", r"\W*(let me (look|check|think|see)|give me a (moment|second)|hang on|one (second|moment)|still (digging|looking))\b"),
    ("Attentive", r"\W*(heads up|.{1,120}, and you have no alarm set here|reminder|time's up|break's over|you asked me to remind|it's .{1,20} and this is your alarm|good (morning|afternoon|evening)\. it's .{1,14}, and this is your alarm|still me)\b"),
    ("Pleased", r"\W*(crossed off|that's the list done|you came (1st|2nd|3rd|first|second|third)\b|done|sent|good (morning|afternoon|evening)|welcome (back|home)|well done|congratulations|happy (christmas|birthday|new year)|merry christmas|you're welcome|thank you|okay, session over)\b"),
    ("Curious", r".*\?\W*$"),
)


def mood_of(text: str) -> str:
    """The expression that goes with what he is about to say. By its words alone, so it's quick, and plain when there's nothing to go by."""
    text = text.replace("\u2019", "'").strip()
    return next((name for name, words in MOODS if re.match(words, text, re.IGNORECASE | re.DOTALL)), "Neutral")


class Eyes:
    """show() turns his face into that expression. After that he blinks and glances about by himself, as long as nothing else is on his screen and he isn't talking."""

    def __init__(self, cli, screen=None, rnd=random):
        self.cli, self.screen, self.rnd = cli, screen, rnd
        self.now, self.goal, self.name = pose("Neutral"), pose("Neutral"), "Neutral"
        self.look, self.mine = np.zeros(2), None  # where they look now, and the last picture that was his
        self.asked, self.done = threading.Event(), threading.Event()
        self.lock = threading.RLock()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def show(self, name: str) -> None:
        """Returns at once. The first picture is out before it does, so nothing else that draws just after can be overtaken."""
        with self.lock:
            self.name, self.goal = name, pose(name)
            if self.talking():
                self.now, self.look = self.goal, np.zeros(2)
            self.draw()
        self.asked.set()

    def close(self) -> None:
        self.done.set()
        self.asked.set()
        self.thread.join(1)

    def talking(self) -> bool:
        return bool(getattr(getattr(self.cli, "anim_controller", None), "playing_audio", False))

    def draw(self, eyes=None, shut: float = 0.0) -> None:
        self.mine = picture(self.now if eyes is None else eyes, shut, tuple(self.look))
        self.cli.display_image(self.mine)

    def free(self) -> bool:
        """Whether what's on his screen is still his eyes, and he may move them."""
        if self.done.is_set() or self.asked.is_set() or self.talking() or self.mine is None:
            return False
        return self.screen is None or self.screen.shown is self.mine and not self.screen.busy()

    def move(self, goal, look, seconds: float) -> bool:
        """Ease to there. False if something else came up."""
        was, looked, began = self.now, self.look, time.monotonic()
        while True:
            part = min(1.0, (time.monotonic() - began) / seconds)
            eased = 1 - (1 - part) ** 3
            with self.lock:
                if not self.free():
                    self.settle(goal)
                    return False
                self.now, self.look = was + (goal - was) * eased, looked + (np.array(look, float) - looked) * eased
                self.draw()
            if part >= 1:
                return True
            self.done.wait(FRAME_S)

    def settle(self, goal) -> None:
        """If it's that he has begun to speak: the rest of the way in one picture, eyes open, then still."""
        if self.talking() and self.mine is not None and (self.screen is None or self.screen.shown is self.mine):
            self.now, self.look = goal, np.zeros(2)
            self.draw()

    def blink(self) -> None:
        for seconds, first, last in ((SHUT_S, 0.0, 1.0), (OPEN_S, 1.0, 0.0)):
            began = time.monotonic()
            while True:
                part = min(1.0, (time.monotonic() - began) / seconds)
                with self.lock:
                    if not self.free():
                        self.settle(self.now)  # or they'd stay shut for as long as he talks
                        return
                    self.draw(shut=first + (last - first) * part)
                if part >= 1:
                    break
                self.done.wait(FRAME_S)

    def turning(self) -> int:
        """1 while he turns to his left, which is to the right as you look at him, -1 to his right, or 0."""
        try:
            more = self.cli.right_wheel_speed.mmps - self.cli.left_wheel_speed.mmps
        except AttributeError:
            return 0
        return 0 if abs(more) < TURN_MM_S else 1 if more > 0 else -1

    def run(self) -> None:
        between = lambda span: time.monotonic() + self.rnd.uniform(*span)
        blink, glance, back = between(BLINK_S), between(GLANCES_S), None
        while not self.done.is_set():
            try:
                if self.asked.wait(FRAME_S * 2):
                    self.asked.clear()
                    if self.done.is_set():
                        return
                    self.move(self.goal, (0, 0), CHANGE_S)
                    back, glance = None, between(GLANCES_S)
                    continue
                if not self.free():
                    continue
                at, awake = time.monotonic(), self.name != "Asleep"
                way = self.turning() * 7.0 if awake else 0.0
                if way and self.look[0] != way:
                    self.move(self.goal, (way, 0), GLANCE_S)
                    back = at + 0.4
                elif way:
                    back = at + 0.2  # still turning
                elif back and at > back:
                    self.move(self.goal, (0, 0), GLANCE_S)
                    back, glance = None, between(GLANCES_S)
                elif awake and at > blink:
                    self.blink()
                    blink = between(BLINK_S) if self.rnd.random() > 0.15 else time.monotonic() + 0.15  # now and then twice
                elif awake and at > glance and not back:
                    self.move(self.goal, (self.rnd.choice((-1, 1)) * self.rnd.uniform(3, 6), self.rnd.uniform(-3, 2)), GLANCE_S)
                    back = between(STAY_S)
            except Exception as e:  # only decoration, so it must never stop him
                print(f"(eyes: {e})", flush=True)
                self.done.wait(5)


def main() -> int:
    from PIL import ImageDraw
    shows = [(name, still(name)) for name in FACES] + [(f"blink {shut}", picture(pose("Neutral"), shut)) for shut in (0.3, 0.7, 1.0)] + \
            [("turning left", picture(pose("Neutral"), 0, (7, 0))), ("half way to Pleased", picture((pose("Neutral") + pose("Pleased")) / 2)), ("tired blink", picture(pose("Tired"), 0.6))]
    sheet = Image.new("L", (5 * 200, (len(shows) + 4) // 5 * 126), 60)
    for i, (name, image) in enumerate(shows):
        rows = np.repeat(np.array(image), 2, axis=0)
        sheet.paste(Image.fromarray(rows).convert("L").resize((192, 96), Image.Resampling.NEAREST), (i % 5 * 200 + 4, i // 5 * 126 + 4))
        ImageDraw.Draw(sheet).text((i % 5 * 200 + 8, i // 5 * 126 + 104), name, fill=255)
    out = Path(__file__).resolve().parent / "camera_log" / "faces.png"
    sheet.save(out)
    print(out)
    for text in ("Sorry, I couldn't get an answer from Claude just now.", "Let me look that up.", "Reminder: check the oven.", "Done.", "For what time?", "It's 9 degrees and cloudy.", "Welcome back. How was the exam?",
                 "Good morning. It's half ten, and this is your alarm. Call me and I'll stop.", "You have no alarm set.", "I can only do timers from five seconds to a day."):
        print(f"{mood_of(text):10} {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
