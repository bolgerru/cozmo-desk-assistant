"""Holds Cozmo's connection while nothing else is using him, so he doesn't switch himself off. Never moves him.

Run:  .venv\\Scripts\\python.exe cozmo_stay.py      (Ctrl+C to stop, or create the file stay.stop)
      At night, or in the dark, he shows his sleeping face (cozmo_sleep.py).
      add --light to write how light the room is to light.jsonl twice a minute. Only two numbers: no picture is kept.

Meant for when he is on his charger. It writes his battery and charging state to stay.log every minute, and connects again if he drops out.
"""

import json
import sys
import time
from pathlib import Path

import pycozmo

from cozmo_light import Light
from cozmo_say import robot, talking_lock
from cozmo_sleep import Sleeping, asleep
from cozmo_test import on_cozmo_network

HERE = Path(__file__).resolve().parent
LOG, STOP = HERE / "stay.log", HERE / "stay.stop"


def note(text: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {text}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(line + "\n")


def hold(cli) -> None:
    """Returns when asked to stop. Raises ConnectionError once he goes quiet."""
    heard = [time.monotonic()]
    cli.add_handler(pycozmo.event.EvtRobotStateUpdated, lambda *_: heard.__setitem__(0, time.monotonic()))
    next_note = time.monotonic() + 2  # his first report takes a moment
    light, next_light = Light(cli) if "--light" in sys.argv else None, time.monotonic() + 3
    face, seen, dozing = Sleeping(cli), None, False
    while not STOP.exists():
        time.sleep(0.5)
        dozing = asleep(cli.robot_on_charger, seen, was=dozing)
        face.on() if dozing else face.off()
        if time.monotonic() - heard[0] > 10:
            raise ConnectionError("he stopped reporting")
        if light and time.monotonic() > next_light:
            next_light = time.monotonic() + 30
            seen = light.look()
            with open(HERE / "light.jsonl", "a", encoding="utf-8") as log:
                log.write(json.dumps({"at": round(time.time()), "clock": time.strftime("%H:%M:%S"), "p25": seen and round(seen[0]), "p90": seen and round(seen[1])}) + "\n")
        if time.monotonic() > next_note:
            next_note = time.monotonic() + 60
            note(f"connected, {cli.battery_voltage:.2f} V, {'on' if cli.robot_on_charger else 'OFF'} his charger")


def main() -> int:
    STOP.unlink(missing_ok=True)
    LOG.write_text("", encoding="utf-8")
    while not STOP.exists():
        if not on_cozmo_network():
            note("not on Cozmo's Wi-Fi")
        else:
            try:
                with talking_lock(wait=5), robot() as cli:
                    hold(cli)
            except KeyboardInterrupt:
                break
            except (OSError, pycozmo.exception.PyCozmoException) as e:
                note(f"lost him: {type(e).__name__} {e}")
        for _ in range(20):
            if STOP.exists():
                break
            time.sleep(0.5)
    STOP.unlink(missing_ok=True)
    note("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
