"""How light the room is, by his camera, for knowing when it's night and when the owner is up. Keeps numbers, never a picture."""

import time

import numpy as np
import pycozmo


class Light:
    """Call look() now and then. It switches his camera on for a moment and gives (p25, p90), or None if no picture came."""

    def __init__(self, cli):
        self.cli, self.latest, self.count = cli, None, 0
        cli.add_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)

    def on_image(self, _, image) -> None:
        gray = np.asarray(image.convert("L"))[::8, ::8][:, 2:]  # the left edge has a noisy strip
        self.latest, self.count = (float(np.percentile(gray, 25)), float(np.percentile(gray, 90))), self.count + 1

    def look(self, seconds: float = 3.0) -> tuple[float, float] | None:
        self.latest, self.count = None, 0
        self.cli.enable_camera()
        end = time.monotonic() + seconds + 3
        while time.monotonic() < end and self.count < seconds * 10:  # his camera sets its own exposure, which takes a second or so
            time.sleep(0.05)
        self.cli.enable_camera(False)
        return self.latest

    def close(self) -> None:
        self.cli.del_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)
