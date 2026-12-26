"""Cozmo's sleeping face: two closed eyes that rise and fall as he breathes, and a z drifting up now and then. No wheels, head or lift.

The owner asked: so you can see he's asleep when he is on his charger at night. cozmo_stay.py and cozmo_alive.py use it.
Look at it on him:  .venv\\Scripts\\python.exe cozmo_sleep.py     (12 seconds)
"""

import math
import sys
import threading
import time

import numpy as np
from PIL import Image, ImageDraw

BREATH_S, FRAME_S = 5.0, 0.2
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


class Sleeping:
    """on() when he should look asleep and off() when not. Both are safe to call again and again."""

    def __init__(self, cli):
        self.cli, self.thread, self.done = cli, None, None

    def on(self) -> None:
        if self.thread:
            return
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.breathe, args=(self.done,), daemon=True)
        self.thread.start()

    def breathe(self, done) -> None:
        began, last = time.monotonic(), None
        try:
            while not done.is_set():
                now = picture(time.monotonic() - began)
                if last is None or now.tobytes() != last:
                    self.cli.display_image(now)
                    last = now.tobytes()
                done.wait(FRAME_S)
        except Exception as e:  # only decoration
            print(f"(sleeping face: {e})", flush=True)

    def off(self) -> None:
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
        time.sleep(12)
        face.off()
        time.sleep(0.3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
