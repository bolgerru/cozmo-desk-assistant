"""Show Cozmo's edge sensor live while you move him by hand. His wheels are never driven.

Run:  .venv\\Scripts\\python.exe edge_check.py [seconds, default 40]
"""

import sys
import time

import pycozmo
from pycozmo.robot import RobotStatusFlag

from cozmo_say import robot, talking_lock
from cozmo_test import on_cozmo_network


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 40
    if not on_cozmo_network():
        print("FAIL: this PC is not on Cozmo's Wi-Fi.")
        return 2
    ground, edge = [], []
    try:
        with talking_lock(wait=10), robot() as cli:
            def reading(_, pkt):
                seen = pkt.status & RobotStatusFlag.CLIFF_DETECTED
                (edge if seen else ground).append(pkt.cliff_data_raw[0])

            cli.add_handler(pycozmo.protocol_encoder.RobotState, reading)
            print("Wheels are off. Hold him level and slide his front slowly over the edge and back.")
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                time.sleep(0.5)
                if cli.robot_status & RobotStatusFlag.CLIFF_DETECTED:
                    state = "EDGE"
                elif ground:
                    state = "desk"
                else:
                    continue
                print(f"{state}   sensor {(edge if state == 'EDGE' else ground)[-1]}", flush=True)
    except OSError:
        print("FAIL: Cozmo is busy with another script.")
        return 3
    except pycozmo.exception.PyCozmoException as e:
        print(f"FAIL: {e}")
        return 1
    for name, values in (("Desk", ground), ("Edge", edge)):
        print(f"{name}: " + (f"{min(values)} to {max(values)} ({len(values)} readings)" if values else "never seen"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
