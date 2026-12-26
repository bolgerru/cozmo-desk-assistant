"""Cozmo's sleeping face: two closed eyes that rise and fall as he breathes, and a z drifting up now and then. No wheels, head or lift.
Spoken to, he wakes up tired: one eye, then the other, a heavy blink, and half-open lids until he has answered. Then they sink shut again.

The owner asked: so you can see he's asleep when he is on his charger at night. cozmo_stay.py and cozmo_alive.py use it.
Look at it on him:  .venv\\Scripts\\python.exe cozmo_sleep.py     (20 seconds)
"""

import math
import sys
import threading
import time

import numpy as np
from PIL import Image, ImageDraw

BREATH_S, FRAME_S = 5.0, 0.2
# How far open each eye is as he wakes, from 0 to 1, by seconds since he was called (the owner asked)
WAKING = (((0.2, 0), (0.6, 0.32), (0.9, 0.28), (1.1, 0), (1.3, 0), (1.7, 0.75), (2.1, 0.55)),
          ((0.4, 0), (0.8, 0.2), (0.9, 0.2), (1.1, 0), (1.45, 0), (1.9, 0.7), (2.1, 0.55)))
WAKE_S = 2.1
TIRED = ((0, 0.55), (3.6, 0.42), (3.9, 0), (4.2, 0), (4.6, 0.55))  # then over and over: they sink, and a slow blink
TIRED_S = 4.6
NODDING = ((0, 0.5), (0.5, 0.15), (0.8, 0.3), (1.4, 0))  # off to sleep again
NIGHT = (23, 5)  # asleep between these hours whatever the light. Outside them, only in the dark or when told to rest
DARK, LIGHT = 16, 20  # the same as jarvis_rest.py: 25th percentile of the picture


def picture(at: float) -> Image.Image:
    """at: seconds since he nodded off."""
    big = Image.new("1", (128, 64))
    draw = ImageDraw.Draw(big)
    breath = math.sin(2 * math.pi * at / BREATH_S)
    y = 34 + round(2 * breath) * 1.0
    for x in (38, 90):
        draw.arc((x - 17, y - 16, x + 17, y + 8 + breath), 25, 155, fill=1, width=4)  # lids shut, curving down
    for i in range(2):  # the z's, half a turn apart, rising from beside his right eye and growing
        up = (at / (2 * BREATH_S) + i / 2) % 1.0
        if at < BREATH_S or up > 0.7:
            continue
        size, x0, y0 = 4 + 7 * up, 104 + 10 * up, 24 - 24 * up
        draw.line([(x0, y0), (x0 + size, y0), (x0, y0 + size), (x0 + size, y0 + size)], fill=1, width=2)
    return Image.fromarray(np.array(big)[::2])  # his screen shows every other row


def eyes(left: float, right: float) -> Image.Image:
    """His eyes with heavy lids, each this far open. At 0 they are the closed ones of picture()."""
    seen, down = np.zeros((64, 128), bool), np.arange(64)
    for middle, side, far in ((38, -1, left), (90, 1, right)):
        half = 16 - far
        droop = 11 * min(1.0, 3 * far) * (1 - far)  # half open, the lids hang down on the outside, and there's a fold above them
        for x in range(math.ceil(-half), math.floor(half) + 1):
            across = x / half
            bend = 4 * (1 - far) * (1 - across ** 2)  # lids curve down when shut
            corner = 6 * max(0.0, abs(across) - 0.6) ** 2 / 0.16
            top = 37 - 25 * far + bend + max(droop * across * side, corner * max(0.0, 2 * far - 1))
            bottom = 41 + 11 * far + bend - corner * min(1.0, 2 * far)
            seen[(down >= round(top)) & (down < round(bottom)), middle + x] = True
            if 0.2 < far < 0.65:
                fold = round(top - 6 + 2 * across ** 2)
                seen[fold - fold % 2, middle + x] = True  # his screen shows only the even rows
    return Image.fromarray(seen[::2])


def along(keys, at: float) -> float:
    return float(np.interp(at, *zip(*keys)))


def waking(at: float, still: bool = False) -> Image.Image:
    """at: seconds since he was called. still: no blinking, as new pictures beside his voice can break it up."""
    if still:
        return eyes(0.5, 0.5)
    if at < WAKE_S:
        return eyes(*(along(keys, at) for keys in WAKING))
    return eyes(*[along(TIRED, (at - WAKE_S) % TIRED_S)] * 2)


class Sleeping:
    """on() when he should look asleep and off() when not. Both are safe to call again and again. wake() when he's called: if he was asleep, awake() is
    then what his eyes look like, until the next on() or off(). cozmo_screen.Screen draws it, whenever nothing else is on his face."""

    def __init__(self, cli):
        self.cli, self.thread, self.done, self.woke = cli, None, None, None
        cli.sleeper = self  # so that he isn't given wide-open eyes while he's half asleep (cozmo_listen.say)

    def on(self) -> None:
        if self.thread:
            return
        nodding, self.woke = self.woke is not None, None
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.breathe, args=(self.done, nodding), daemon=True)
        self.thread.start()

    def breathe(self, done, nodding: bool = False) -> None:
        began, last, drawn = time.monotonic(), None, 0.0
        try:
            while nodding and not done.is_set() and (at := time.monotonic() - began) < NODDING[-1][0]:
                self.cli.display_image(eyes(*[along(NODDING, at)] * 2))
                done.wait(FRAME_S / 2)
            began = time.monotonic()
            while not done.is_set():
                now = picture(time.monotonic() - began)
                if now.tobytes() != last or time.monotonic() - drawn > 1:  # not drawn for a while, Screen would think he had finished
                    self.cli.display_image(now)
                    last, drawn = now.tobytes(), time.monotonic()
                done.wait(FRAME_S)
        except Exception as e:  # only decoration
            print(f"(sleeping face: {e})", flush=True)

    def wake(self) -> None:
        if not self.thread:
            return  # he didn't look asleep
        self.done.set()
        self.thread.join(timeout=1)
        self.thread, self.woke = None, time.monotonic()
        self.cli.waking = self.woke + WAKE_S  # until then the listening bars wait (cozmo_screen.Levels)
        if getattr(self.cli, "screen", None):
            self.cli.screen.free()

    def awake(self) -> Image.Image | None:
        woke = self.woke
        return None if woke is None else waking(time.monotonic() - woke, self.cli.anim_controller.playing_audio)

    def off(self) -> None:
        self.woke = None
        if self.thread:
            self.done.set()
            self.thread.join(timeout=1)
            self.thread = None
            try:
                self.cli.clear_screen()
            except Exception:
                pass


def asleep(on_charger: bool, seen: tuple[float, float] | None, resting: bool = False, was: bool = False, hour: int | None = None) -> bool:
    """Whether he should look asleep. was: whether he does now, so that light half way between doesn't make him blink."""
    hour = time.localtime().tm_hour if hour is None else hour
    if not on_charger:
        return False
    if resting or hour >= NIGHT[0] or hour < NIGHT[1]:
        return True
    return seen is not None and seen[0] < (LIGHT if was else DARK)


def main() -> int:
    from cozmo_say import robot, talking_lock
    with talking_lock(wait=5), robot() as cli:
        face = Sleeping(cli)
        face.on()
        time.sleep(7)
        face.wake()
        end = time.monotonic() + 8
        while time.monotonic() < end:
            cli.display_image(face.awake())
            time.sleep(0.1)
        face.on()
        time.sleep(5)
        face.off()
        time.sleep(0.3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
