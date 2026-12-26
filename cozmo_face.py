"""Finds a face in Cozmo's camera, so he can look at whoever is talking to him.

It finds any face and doesn't know whose it is. Everything happens on this PC, and no pictures are saved.

Run:  .venv\\Scripts\\python.exe cozmo_face.py [seconds, default 20]
Says where he sees a face, following it with his head only. His wheels are never driven here.
"""

import math
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pycozmo

from charger_logo import SEEING
from pycozmo.protocol_encoder import EnableCamera, ImageSendMode

from cozmo_marker import camera_matrix, scrambled
from cozmo_say import robot, talking_lock
from cozmo_test import on_cozmo_network

MODEL = Path(__file__).resolve().parent / "models" / "face" / "face_detection_yunet_2023mar.onnx"
SURE = 0.7  # how sure the finder must be, 0 to 1
LOOK_UP = math.radians(32)  # roughly towards someone sitting at the desk
HEAD_LOW, HEAD_HIGH = math.radians(5), math.radians(42)


class FaceFinder:
    def __init__(self, cli):
        self.cli, self.latest, self.matrix = cli, None, None
        self.unanswered = 0  # single pictures asked for that never came
        self.net = cv2.FaceDetectorYN.create(str(MODEL), "", (320, 240), SURE)
        cli.add_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)

    def on_image(self, _, image) -> None:
        self.latest = image

    def close(self) -> None:
        self.cli.del_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)

    def in_picture(self, picture: np.ndarray) -> tuple[float, float] | None:
        """The middle of the biggest face in an RGB picture, or None."""
        height, width = picture.shape[:2]
        self.net.setInputSize((width, height))
        with SEEING:
            _, faces = self.net.detect(cv2.cvtColor(picture, cv2.COLOR_RGB2BGR))
        if faces is None:
            return None
        x, y, w, h = max(faces, key=lambda f: f[2] * f[3])[:4]
        return float(x + w / 2), float(y + h / 2)

    def look(self, seconds: float = 0.9, settle: float = 0.3, single: bool = False) -> tuple[float, float] | None:
        """Where a face is from where he is looking: angles to his left and up. None if there isn't one.

        Needs his body still, and his camera on. With single, it asks for one picture at a time instead, which leaves
        the Wi-Fi free for his voice.
        """
        time.sleep(settle)  # let any picture taken while moving go by
        self.latest, end, tried = None, time.monotonic() + seconds, 0
        arrived = False
        if single:
            mode = ImageSendMode.SingleShot if self.unanswered < 3 else ImageSendMode.Stream
            self.cli.conn.send(EnableCamera(image_send_mode=mode))
        while time.monotonic() < end and tried < 4:
            image, self.latest = self.latest, None
            if image is None or self.cli.camera_config is None:
                time.sleep(0.02)
                continue
            arrived = True
            if scrambled(np.array(image.convert("L"))):
                continue
            tried += 4 if single else 1
            if self.matrix is None:
                self.matrix = camera_matrix(self.cli, image.width)
            found = self.in_picture(np.array(image.convert("RGB")))
            if found:
                m = self.matrix
                return math.atan((m[0, 2] - found[0]) / m[0, 0]), math.atan((m[1, 2] - found[1]) / m[1, 1])
        if single:
            self.unanswered = 0 if arrived and self.unanswered < 3 else self.unanswered + 1
        return None


class Follower:
    """Keeps his head, and his body if he may turn, pointed at a face, while something else does the talking.

    turn(left) turns his body by an angle and returns whether it could. Leave it out to move only his head.
    """

    def __init__(self, cli, finder: FaceFinder, turn=None, seen=None):
        self.cli, self.finder, self.turn, self.seen = cli, finder, turn, seen
        self.head, self.trouble, self.turns = LOOK_UP, None, 0
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def __enter__(self):
        self.cli.following = True
        self.cli.set_head_angle(self.head, max_speed=4.0)
        self.thread.start()
        return self

    def __exit__(self, *_) -> None:
        self.stopping.set()
        self.thread.join(8)
        self.cli.following = False

    def run(self) -> None:
        try:
            self.follow()
        except Exception as e:  # passed on by whoever started this, as a thread can't stop the outing itself
            self.trouble = e

    def follow(self) -> None:
        sweep, lost, last_side = [], 0, 1
        moved, settled = True, False
        while not self.stopping.is_set():
            found = self.finder.look(0.8, 0.35 if moved else 0.0, single=True)
            moved = False
            if self.stopping.is_set():
                return
            if found:
                left, up = found
                sweep, lost, settled = [], 0, True
                if self.seen:
                    self.seen(left)
                if abs(up) > math.radians(4):
                    self.head = head_for(self.head, up)
                    self.cli.set_head_angle(self.head, max_speed=3.0)
                    moved = True
                if abs(left) > math.radians(10):
                    last_side = math.copysign(1, left)
                    moved = self.body(left) or moved
                continue
            if not settled:  # nobody straight ahead, so turn to where the owner usually is
                settled = True
                moved = self.body(0.0)
                continue
            lost += 1
            if lost < 2 or not self.turn:
                continue
            if lost == 2:  # first the way the face was going, then the other side, then back to the middle
                sweep = [25 * last_side, 25 * last_side, -75 * last_side, -25 * last_side, 50 * last_side]
            if sweep:
                moved = self.body(math.radians(sweep.pop(0)))
            elif lost > 20:
                lost = 1  # look round again now and then

    def body(self, left: float) -> bool:
        if self.turn and self.turn(left):
            self.turns += 1
            return True
        return False


def head_for(head: float, up: float) -> float:
    """The head angle that puts a face in the middle of the picture."""
    return max(HEAD_LOW, min(HEAD_HIGH, head + up))


def main() -> int:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 20
    if not on_cozmo_network():
        print("FAIL: this PC is not on Cozmo's Wi-Fi.")
        return 2
    try:
        with talking_lock(wait=5), robot() as cli:
            finder, head, seen = FaceFinder(cli), LOOK_UP, 0
            cli.enable_camera()
            cli.set_lift_height(32.0)
            cli.set_head_angle(head)
            time.sleep(1)
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                found = finder.look()
                if found is None:
                    print("No face", flush=True)
                    continue
                seen += 1
                left, up = math.degrees(found[0]), math.degrees(found[1])
                print(f"Face {abs(left):.0f} degrees to his {'left' if left > 0 else 'right'}, "
                      f"{abs(up):.0f} {'above' if up > 0 else 'below'} the middle", flush=True)
                head = head_for(head, found[1])
                cli.set_head_angle(head, max_speed=3.0)
            cli.enable_camera(False)
            print(f"Seen {seen} times.")
            return 0 if seen else 1
    except KeyboardInterrupt:
        return 0
    except OSError:
        print("FAIL: Cozmo is busy. Press Q in the other script first.")
        return 3
    except pycozmo.exception.PyCozmoException as e:
        print(f"FAIL: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
