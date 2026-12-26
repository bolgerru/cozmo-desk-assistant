"""Claude's starburst on Cozmo's face while Claude is thinking. No wheels, head or lift.

Look at it on him:  .venv\\Scripts\\python.exe cozmo_loading.py     (6 seconds)
"""

import math
import sys
import threading

import numpy as np
from PIL import Image, ImageDraw

# Claude's starburst (the owner asked; before that it was a ring of dots). How long each ray is, and how far off its even place, in degrees
RAYS = ((1.0, 0), (0.82, 3), (0.95, -3), (0.78, 2), (1.0, -2), (0.86, 4), (0.92, 0), (0.8, -4), (1.0, 2), (0.84, -2), (0.94, 3), (0.76, -1))
BREATHS, STEPS = 6, 18  # breaths in one time round, and pictures in a breath
STEP_S = 0.075
BIG = 4  # drawn this much larger, then shrunk, so the edges come out clean


def picture(step: int) -> Image.Image:
    full = Image.new("L", (128 * BIG, 64 * BIG))
    draw = ImageDraw.Draw(full)
    turned = 2 * math.pi * step / (BREATHS * STEPS)
    for i, (long, off) in enumerate(RAYS):
        angle = turned + 2 * math.pi * i / len(RAYS) + math.radians(off)
        breath = 0.5 - 0.5 * math.cos(2 * math.pi * (step / STEPS - 0.12 * math.sin(2 * math.pi * i / len(RAYS))))  # one side a little ahead of the other
        r = 30.5 * long * (0.6 + 0.4 * breath)
        x, y = math.cos(angle), math.sin(angle)
        near, far = 1.1, 1.7 + 0.5 * breath  # half its width, at the middle and near the tip
        shape = [(0 - y * near, 0 + x * near), (r * x - y * far, r * y + x * far), (r * x + y * far, r * y - x * far), (0 + y * near, 0 - x * near)]
        draw.polygon([((64 + px) * BIG, (32 + py) * BIG) for px, py in shape], fill=255)
        draw.ellipse([(64 + r * x - far) * BIG, (32 + r * y - far) * BIG, (64 + r * x + far) * BIG, (32 + r * y + far) * BIG], fill=255)
    small = np.array(full.resize((128, 64), Image.Resampling.BOX)) > 110
    return Image.fromarray(small[::2])  # his screen shows every other row


PICTURES = [picture(i) for i in range(BREATHS * STEPS)]


class Loading:
    """start() when he begins thinking, stop() before he talks or listens. Both are safe to call twice."""

    def __init__(self):
        self.thread, self.done = None, threading.Event()
        self.rest = None  # cozmo_alive.py: puts his usual eyes back

    def start(self, cli) -> None:
        self.stop()
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.spin, args=(cli, self.done), daemon=True)
        self.thread.start()

    def spin(self, cli, done) -> None:
        step = 0
        try:
            while not done.is_set():
                cli.display_image(PICTURES[step % len(PICTURES)])
                step += 1
                done.wait(STEP_S)
            self.rest() if self.rest else cli.clear_screen()
        except Exception as e:  # only decoration, so it must never stop him answering
            print(f"(loading picture: {e})")

    def stop(self) -> None:
        if self.thread:
            self.done.set()
            self.thread.join(timeout=1)
            self.thread = None


loading = Loading()


def main() -> int:
    import time
    from cozmo_say import robot, talking_lock
    from cozmo_test import on_cozmo_network
    if not on_cozmo_network():
        print("Not on Cozmo's Wi-Fi.")
        return 2
    with talking_lock(wait=5), robot() as cli:
        loading.start(cli)
        time.sleep(6)
        loading.stop()
        time.sleep(0.3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
