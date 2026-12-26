"""Cozmo smoke test: connect, show battery voltage, move head, play a short sound.

Desk-safe: this script never sends a wheel or lift command. If the robot reports
its wheels moving, it sends a stop and the test fails.

Run:  .venv\\Scripts\\python.exe cozmo_test.py
"""

import math
import socket
import struct
import sys
import tempfile
import time
import wave
from pathlib import Path

import pycozmo
from pycozmo.robot import RobotStatusFlag

VOLUME = 30000  # 0-65535
HEAD_TOLERANCE_DEG = 6.0


def on_cozmo_network() -> bool:
    """True if Windows would reach Cozmo from a 172.31.1.x address. Sends no packets."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(pycozmo.ROBOT_ADDR)
        except OSError:
            return False
        return s.getsockname()[0].startswith("172.31.1.")


def write_beeps(path: Path) -> None:
    """Two short rising beeps, 16-bit mono at 22050 Hz."""
    rate = 22050
    samples = []
    for freq in (660, 990):
        n = int(rate * 0.18)
        for i in range(n):
            fade = min(1.0, i / 400, (n - i) / 400)
            samples.append(int(14000 * fade * math.sin(2 * math.pi * freq * i / rate)))
        samples += [0] * int(rate * 0.05)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def wait_until(condition, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return bool(condition())


def main() -> int:
    if not on_cozmo_network():
        print("FAIL: this PC is not on Cozmo's Wi-Fi (no 172.31.1.x address). Nothing was sent.")
        return 2

    results = {}
    wheels_moved = []

    with pycozmo.connect() as cli:
        print("Connected.")

        def watch_wheels(client, *_):
            if client.robot_status & RobotStatusFlag.ARE_WHEELS_MOVING:
                if not wheels_moved:
                    client.stop_all_motors()
                wheels_moved.append(True)

        cli.add_handler(pycozmo.event.EvtRobotStateUpdated, watch_wheels)

        results["battery"] = wait_until(lambda: cli.battery_voltage > 0, 5)
        print(f"Battery: {cli.battery_voltage:.2f} V"
              f"  (on charger: {cli.robot_on_charger}, charging: {cli.robot_charging})")

        results["head"] = True
        for target in (25.0, -10.0, 5.0):
            cli.set_head_angle(math.radians(target), max_speed=3.0)
            ok = wait_until(
                lambda: abs(cli.head_angle.degrees - target) <= HEAD_TOLERANCE_DEG, 3)
            print(f"Head: asked {target:+.0f} deg, reports {cli.head_angle.degrees:+.1f} deg")
            results["head"] = results["head"] and ok

        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "beeps.wav"
            write_beeps(wav)
            cli.set_volume(VOLUME)
            sent = []
            cli.add_handler(pycozmo.event.EvtAudioCompleted, lambda *_: sent.append(True))
            cli.play_audio(str(wav))
            results["sound sent"] = wait_until(lambda: bool(sent), 5)
            time.sleep(1.0)
        # The robot can't confirm audible output, so a person has to listen for it.
        print("Sound: two rising beeps sent. Did you hear them?")

        results["wheels still"] = not wheels_moved

    for name, ok in results.items():
        print(f"{'PASS' if ok else 'FAIL'}: {name}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
