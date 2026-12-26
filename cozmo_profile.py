"""Where his time goes: adds up every pause, drive and turn of a run by the line that asked for it, and prints the biggest at the end.

Used by cozmo_alive.py --profile. It changes nothing he does.
"""

import os
import sys
import threading
import time
from collections import defaultdict

OURS = ("block_play.py", "block_games.py", "cozmo_alive.py", "cozmo_desk.py", "cozmo_moods.py", "charger_logo.py", "cozmo_listen.py", "cozmo_explore.py")
spent, times = defaultdict(float), defaultdict(int)
deep = threading.local()


def caller(skip: tuple = ()) -> str:
    """The nearest line of our own code, and who called that."""
    frame, names = sys._getframe(2), []
    while frame and len(names) < 3:
        name = os.path.basename(frame.f_code.co_filename)
        if name in OURS and frame.f_code.co_name not in skip:
            names.append(f"{name[:-3]}:{frame.f_lineno} {frame.f_code.co_name}")
        frame = frame.f_back
    return " < ".join(names)


def start() -> None:
    main, sleep = threading.get_ident(), time.sleep

    def timed_sleep(seconds: float) -> None:
        if threading.get_ident() != main or getattr(deep, "on", False):
            return sleep(seconds)
        began = time.monotonic()
        sleep(seconds)
        where = "wait  " + caller()
        spent[where] += time.monotonic() - began
        times[where] += 1

    time.sleep = timed_sleep
    from cozmo_explore import Driver
    for name in ("travel", "turn"):
        real = getattr(Driver, name)

        def timed(self, *args, real=real, name=name, **more):
            began, deep.on = time.monotonic(), True
            try:
                return real(self, *args, **more)
            finally:
                deep.on = False
                where = f"{name:6}" + caller(("travel", "turn", "timed"))
                spent[where] += time.monotonic() - began
                times[where] += 1

        setattr(Driver, name, timed)


def report(most: int = 45) -> str:
    total = sum(spent.values())
    kinds = defaultdict(float)
    for where, seconds in spent.items():
        kinds[where[:6].strip()] += seconds
    lines = [f"Time: {total:.0f} s counted. " + ", ".join(f"{k} {v:.0f} s" for k, v in sorted(kinds.items(), key=lambda i: -i[1]))]
    lines += [f"  {seconds:6.1f} s {times[where]:4}x  {where}" for where, seconds in sorted(spent.items(), key=lambda i: -i[1])[:most]]
    return "\n".join(lines)
