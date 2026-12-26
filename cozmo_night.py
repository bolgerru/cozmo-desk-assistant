"""Seeing in the dark: when the room goes dark his headlight comes on and his camera collects light for longer.

Part of cozmo_alive.py, not a script. Saves no pictures. Found, when the light was switched off during a run:
with these settings he reads his charger's logo from 24 cm in a black room, and without them he sees nothing.
"""

import time

import numpy as np
import pycozmo
import cozmo_desk
from pycozmo.protocol_encoder import SetCameraParams

DARK = 16  # nine tenths of the picture is darker than this. A black room gives 14 or less, the evening lamp far more
LIGHT = 20  # only a quarter of the picture is darker than this, so the light is back on. In the dark that quarter stays at 10,
# even with a white block shining in his headlight, which half the picture didn't (r55, r58)
IN_A_ROW = 12  # pictures that must agree, about 0.8 s, so his own lift or a block passing by doesn't count
EXPOSURES_MS = (60, 14)  # the shorter one is for a block close up, which his headlight washes out (r72, r73). 5 streaks it (r74)


class NightEyes:
    def __init__(self, cli, say=print):
        self.cli, self.say = cli, say
        self.night, self.count, self.level, self.settle = False, 0, 0, 0
        cli.add_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)

    def on_image(self, _, image) -> None:
        gray = np.asarray(image.convert("L"))[::8, ::8]
        if self.night:
            self.adjust(gray)
        change = np.percentile(gray, 25) > LIGHT if self.night else np.percentile(gray, 90) < DARK
        if not self.night and cozmo_desk.body.get("grabbing"):
            change = False  # a block right in front of his camera isn't a dark room (r168, r173)
        self.count = self.count + 1 if change else 0
        if self.count >= IN_A_ROW:
            self.switch(not self.night)
            self.say("  it's dark, so his headlight is on" if self.night else "  it's light again, so his headlight is off")

    def adjust(self, gray) -> None:  # his pictures have a noisy strip down the left, which must not count
        """A shorter exposure when his headlight dazzles him, a longer one when he can't see much."""
        self.settle -= 1
        if self.settle > 0:
            return
        level, gray = self.level, gray[:, 2:]
        if (gray > 245).mean() > 0.004:
            level = min(level + 1, len(EXPOSURES_MS) - 1)
        elif np.percentile(gray, 99.5) < 45:
            level = max(level - 1, 0)
        if level != self.level:
            self.level, self.settle = level, 4  # pictures until the new exposure shows
            self.expose()

    def expose(self) -> None:
        self.cli.conn.send(SetCameraParams(gain=2.0, exposure_ms=EXPOSURES_MS[self.level] if self.night else 30, auto_exposure_enabled=not self.night))

    def switch(self, night: bool) -> None:
        self.night, self.count, self.level = night, 0, 0
        cozmo_desk.body["dark"] = night and time.monotonic()  # since when, so he doesn't take what's out of its reach for searched
        self.cli.set_head_light(night)
        self.expose()

    def close(self) -> None:
        self.cli.del_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)
        self.switch(False)
