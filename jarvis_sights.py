"""What he recognises in a camera picture, for the outlines over the app's live camera (the owner asked): his blocks, his charger's logo and faces.

The same symbols, logo and face finder as he uses himself, but run by jarvis_app.py, so he isn't slowed down. His own finders want his head level; these don't, as the
owner can tilt it. So it is what he can recognise, not a list of what he is acting on. Pictures are looked at in memory and never kept, and a face is only a face, never whose.
"""

import threading
import time
from pathlib import Path

import cv2
import numpy as np

import block_finder
from charger_logo import SEEING, even_light, find_logo, outlines

FACES = Path(__file__).resolve().parent / "models" / "face" / "face_detection_yunet_2023mar.onnx"
FACE_SURE = 0.7  # as in cozmo_face.py, which would bring in everything for the robot
MATCH, CLEARLY = 0.78, 0.05  # a little stricter than his own, as nothing here checks that it stands on the desk
EVERY_S = 0.2  # rest between pictures, so the PC has time for him
OLD_S = 1.2  # an outline from a picture older than this isn't shown


def blocks(gray: np.ndarray, symbols) -> list[dict]:
    names, table = symbols
    numbers, found, light = np.array([n[0] for n in names]), {}, even_light(gray)
    high, wide = gray.shape
    for outline in outlines(light):
        middle = outline.mean(axis=0)
        for quad in (outline, middle + (outline - middle) * block_finder.PANEL):
            width, height = block_finder.size(quad)
            if height < 11 or not 0.45 < width / height < 1.35 or quad[:, 0].min() < 2 or quad[:, 0].max() > wide - 3 or quad[:, 1].max() > high + 4:
                continue
            flat = block_finder.flatten(light, quad)
            edge = (flat[2:5].mean() + flat[-5:-2].mean() + flat[:, 2:5].mean() + flat[:, -5:-2].mean()) / 4
            if edge > flat[8:-8, 8:-8].mean() - 12:
                continue
            alike = table @ block_finder.even(flat)
            best = int(alike.argmax())
            number, match = int(numbers[best]), float(alike[best])
            if number == block_finder.LOGO or match < MATCH or match - float(alike[numbers != number].max()) < CLEARLY:
                continue
            if number not in found or match > found[number][0]:
                found[number] = match, quad
    return [{"what": f"Block {n}", "at": around(quad, 45 / 26)} for n, (_, quad) in sorted(found.items())]


def around(quad: np.ndarray, grow: float = 1.0) -> list[list[int]]:
    """Its corners, moved out from the symbol to the whole face of the block."""
    middle = quad.mean(axis=0)
    return (middle + (quad - middle) * grow).round().astype(int).tolist()


class Sights:
    def __init__(self):
        self.new, self.waiting = threading.Condition(), None
        self.seen, self.at = [], 0.0
        self.symbols = self.net = self.thread = None

    def look(self, picture: np.ndarray) -> list[dict]:
        """Everything he recognises in a BGR picture: {"what": name, "at": its four corners}."""
        if self.symbols is None:
            self.symbols = block_finder.load()
            self.net = cv2.FaceDetectorYN.create(str(FACES), "", (320, 240), FACE_SURE)
        gray = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)
        found = blocks(gray, self.symbols)
        logo = find_logo(gray)
        if logo and not block_finder.block_not_logo(gray, logo[0]):
            found.append({"what": "Charger", "at": around(logo[0], 1.15)})
        self.net.setInputSize((gray.shape[1], gray.shape[0]))
        with SEEING:
            _, faces = self.net.detect(picture)
        for x, y, w, h in [f[:4] for f in faces] if faces is not None else []:
            found.append({"what": "Face", "at": np.float32([[x, y], [x + w, y], [x + w, y + h], [x, y + h]]).round().astype(int).tolist()})
        return found

    def show(self, jpeg: bytes) -> list[dict]:
        """Hands over the newest picture, and gives what was recognised in the last one looked at. Never waits."""
        with self.new:
            self.waiting = jpeg
            if not (self.thread and self.thread.is_alive()):
                self.thread = threading.Thread(target=self.run, daemon=True)
                self.thread.start()
            self.new.notify()
            return self.seen if time.monotonic() - self.at < OLD_S else []

    def run(self) -> None:
        while True:
            with self.new:
                while self.waiting is None:
                    if not self.new.wait(20):  # nobody is watching any more
                        self.seen, self.thread = [], None
                        return
                jpeg, self.waiting, at = self.waiting, None, time.monotonic()
            try:
                picture = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                seen = self.look(picture) if picture is not None else []
            except (cv2.error, ValueError, np.linalg.LinAlgError) as e:
                print(f"Couldn't look at a picture: {type(e).__name__}", flush=True)
                seen = []
            with self.new:
                self.seen, self.at = seen, at
            time.sleep(EVERY_S)
