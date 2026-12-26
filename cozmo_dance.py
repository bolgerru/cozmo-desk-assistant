"""A little desk-safe Cozmo dance: head, lift, backpack lights and a tune. No wheels.

Run:  .venv\\Scripts\\python.exe cozmo_dance.py
"""

import math
import struct
import sys
import tempfile
import time
import wave
from pathlib import Path

import pycozmo
from pycozmo import lights

from cozmo_say import robot, talking_lock
from cozmo_test import VOLUME, on_cozmo_network

BEAT = 0.4  # seconds
# One entry per beat: two half-beat notes in Hz (0 = rest).
TUNE = [(523, 659), (784, 659), (523, 659), (784, 0),
        (587, 698), (880, 698), (587, 698), (880, 0),
        (523, 659), (784, 1047), (988, 784), (659, 784),
        (1047, 0), (1047, 0), (784, 988), (1047, 1047)]
# (head degrees, lift mm), repeated through the tune.
MOVES = [(30, 45), (-5, 75), (30, 45), (-5, 75), (35, 80), (0, 45), (35, 80), (0, 45)]
COLOURS = [lights.red_light, lights.green_light, lights.blue_light, lights.white_light]


def write_tune(path: Path) -> None:
    rate = 22050
    samples = []
    n = int(rate * BEAT / 2)
    for beat in TUNE:
        for freq in beat:
            for i in range(n):
                fade = min(1.0, i / 300, (n - i) / 1500)
                samples.append(int(14000 * fade * math.sin(2 * math.pi * freq * i / rate)))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def dance(cli) -> bool:
    """Dance on a connected Cozmo. Returns False if his wheels moved."""
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "tune.wav"
        write_tune(wav)
        cli.set_volume(VOLUME)
        try:
            cli.play_audio(str(wav))
            start = time.monotonic()
            for beat in range(len(TUNE)):
                if cli.wheels_moved:
                    break
                head, lift = MOVES[beat % len(MOVES)]
                cli.set_all_backpack_lights(COLOURS[beat % len(COLOURS)])
                cli.set_head_angle(math.radians(head))
                cli.set_lift_height(lift)
                time.sleep(max(0.0, start + (beat + 1) * BEAT - time.monotonic()))
        finally:
            cli.set_head_angle(math.radians(10), max_speed=3.0)
            cli.set_lift_height(32.0, max_speed=3.0)
            cli.set_backpack_lights_off()
            time.sleep(1.0)
    return not cli.wheels_moved


def main() -> int:
    if not on_cozmo_network():
        print("FAIL: this PC is not on Cozmo's Wi-Fi. Nothing was sent.")
        return 2
    try:
        with talking_lock(), robot() as cli:
            ok = dance(cli)
            print(f"Battery: {cli.battery_voltage:.2f} V")
    except OSError:
        print("FAIL: Cozmo is busy with another script.")
        return 3
    except pycozmo.exception.PyCozmoException as e:
        print(f"FAIL: {e}")
        return 1
    print("Dance finished, wheels stayed still." if ok else "FAIL: wheels moved, dance stopped")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
