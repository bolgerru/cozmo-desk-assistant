"""First steps with Cozmo's blocks: find them, light them up, and answer taps. His wheels are never driven here.

Run:  .venv\\Scripts\\python.exe cozmo_blocks.py [seconds, default 60]     (Ctrl+C to stop)

Or:   .venv\\Scripts\\python.exe cozmo_blocks.py --pictures
      cozmo_blocks.py --pictures 3   does only block 3.
      Takes pictures of the blocks with his camera, so he can learn to spot them. They stay in block_pictures/ on this PC.

Shake or tap the blocks to wake them. Each one gets its own colour. Tap one and it flashes white while he beeps.
"""

import queue
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pycozmo
from pycozmo import lights
from pycozmo import protocol_encoder as pe

from cozmo_alive import SOUNDS, Character, listen
from cozmo_marker import scrambled
from cozmo_say import robot, talking_lock
from cozmo_test import on_cozmo_network

COLOURS = [("green", lights.green_light), ("blue", lights.blue_light), ("red", lights.red_light)]
PICTURES = Path(__file__).resolve().parent / "block_pictures"
POSES = [("near", "put it 15 cm in front of him, one side facing him squarely"),
         ("far", "move it back to 30 cm"),
         ("turned", "bring it back to 15 cm and turn it so he sees a corner")]
LOOK_S = 20  # how long to wait for blocks to announce themselves


class Blocks:
    """The blocks he is connected to. Slots 0 to 2, one per block."""

    def __init__(self, cli):
        self.cli, self.news = cli, queue.Queue()
        self.asked = {}  # factory id -> (slot, when)
        cli.add_handler(pe.ObjectTapped, lambda _, p: self.news.put(("tapped", p.object_id)))
        cli.add_handler(pe.ObjectMoved, lambda _, p: self.news.put(("moved", p.object_id)))

    def connected(self) -> list[int]:
        return sorted(self.cli.connected_objects)

    def connect_new(self) -> None:
        cubes = (pe.ObjectType.Block_LIGHTCUBE1, pe.ObjectType.Block_LIGHTCUBE2, pe.ObjectType.Block_LIGHTCUBE3)
        for factory_id, found in list(self.cli.available_objects.items()):
            slot, when = self.asked.get(factory_id, (len(self.asked), 0.0))
            if found.object_type not in cubes or slot > 2 or slot in self.cli.connected_objects:
                continue
            if time.monotonic() - when > 5:  # ask again if it didn't take
                self.asked[factory_id] = (slot, time.monotonic())
                self.cli.conn.send(pe.ObjectConnect(factory_id=factory_id, object_id=slot))

    def light(self, slot: int, light) -> None:
        self.cli.conn.send(pe.CubeId(object_id=slot))
        self.cli.conn.send(pe.CubeLights(states=(light,) * 4))


def play(cli, seconds: float) -> int:
    blocks, taps = Blocks(cli), {}
    with tempfile.TemporaryDirectory() as tmp:
        beep = Path(tmp) / "beep.wav"
        Character.write_sound(beep, SOUNDS["happy"])
        cli.set_volume(listen.loudness.sounds(listen.rest.kind == "night"))
        print("Looking for blocks. Shake or tap them to wake them.", flush=True)
        lit, moved, restore = set(), {}, {}
        start = time.monotonic()
        while time.monotonic() - start < seconds:
            now = time.monotonic()
            blocks.connect_new()
            for slot in blocks.connected():
                if slot not in lit:
                    lit.add(slot)
                    blocks.light(slot, COLOURS[slot % 3][1])
                    print(f"Block {slot + 1} connected. It should be {COLOURS[slot % 3][0]}.", flush=True)
            if not lit and now - start > LOOK_S:
                print("No blocks found. They probably need new batteries.")
                return 1
            for slot in [s for s, when in restore.items() if now > when]:
                del restore[slot]
                blocks.light(slot, COLOURS[slot % 3][1])
            try:
                what, slot = blocks.news.get(timeout=0.05)
            except queue.Empty:
                continue
            if what == "tapped":
                taps[slot] = taps.get(slot, 0) + 1
                print(f"Block {slot + 1} tapped", flush=True)
                blocks.light(slot, lights.white_light)
                restore[slot] = now + 0.6
                cli.play_audio(str(beep))
            elif now - moved.get(slot, 0) > 2:
                moved[slot] = now
                print(f"Block {slot + 1} moved", flush=True)
        for slot in blocks.connected():
            blocks.light(slot, lights.off_light)
        time.sleep(0.3)
    print(f"Finished. Blocks connected: {len(lit)}. Taps heard: {sum(taps.values())}.")
    return 0


def take_pictures(cli, which=(1, 2, 3)) -> int:
    latest = []
    cli.add_handler(pycozmo.event.EvtNewRawCameraImage, lambda _, image: latest.append(image))
    cli.enable_camera()
    cli.set_lift_height(32.0)
    cli.set_head_angle(0.0)
    PICTURES.mkdir(exist_ok=True)
    saved = 0
    for block in which:
        for name, where in POSES:
            input(f"Block {block}: {where}. Then press Enter.")
            for _ in range(3):  # a few of each, in case one is blurred
                latest.clear()
                end = time.monotonic() + 4
                while time.monotonic() < end and not (latest and not scrambled(np.array(latest[-1].convert("L")))):
                    time.sleep(0.05)
                if latest:
                    latest[-1].save(PICTURES / f"block{block}_{name}_{saved:02d}.png")
                    saved += 1
                time.sleep(0.3)
    cli.enable_camera(False)
    print(f"Saved {saved} pictures.")
    return 0 if saved else 1


def main() -> int:
    pictures = "--pictures" in sys.argv
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 and not pictures else 60
    which = [int(a) for a in sys.argv[1:] if a.isdigit()] or [1, 2, 3]
    if not on_cozmo_network():
        print("FAIL: this PC is not on Cozmo's Wi-Fi.")
        return 2
    try:
        with talking_lock(wait=5), robot() as cli:
            return take_pictures(cli, which) if pictures else play(cli, seconds)
    except KeyboardInterrupt:
        print("Stopped by you.")
        return 0
    except OSError:
        print("FAIL: Cozmo is busy. Press Q in the other script first.")
        return 3
    except pycozmo.exception.PyCozmoException as e:
        print(f"FAIL: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
