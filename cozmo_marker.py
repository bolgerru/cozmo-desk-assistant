"""Find the logo on the charger with Cozmo's camera. His wheels are never driven here.

Run:  .venv\\Scripts\\python.exe cozmo_marker.py [seconds, default 40]     live readings of the charger logo
      .venv\\Scripts\\python.exe cozmo_marker.py --printed [seconds]       the printed marker instead (backup)
      .venv\\Scripts\\python.exe cozmo_marker.py --print                   make marker.pdf (print at 100%)

The last picture is kept in camera_check.png on this PC only, so a failed check can be looked at.
"""

import math
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pycozmo
from PIL import Image, ImageDraw, ImageFont

from block_finder import block_not_logo, find_blocks
from charger_logo import find_logo, locate
from cozmo_say import robot, talking_lock
from cozmo_test import on_cozmo_network

HERE = Path(__file__).parent
PICTURES = HERE / "camera_log"  # what he saw at each look of the last desk run, on this PC only
MARKER_ID = 0
MARKER_MM = 50.0  # width of the printed black square
DICTIONARY = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
HEAD_ANGLE = 0.1  # radians, slightly up


def make_pdf(path: Path) -> None:
    dpi = 300
    px = lambda mm: round(mm / 25.4 * dpi)
    page = Image.new("L", (px(210), px(297)), 255)
    marker = cv2.aruco.generateImageMarker(DICTIONARY, MARKER_ID, px(MARKER_MM))
    left, top = px((210 - MARKER_MM) / 2), px(60)
    page.paste(Image.fromarray(marker), (left, top))
    draw, font = ImageDraw.Draw(page), ImageFont.load_default(size=40)
    edge = px(12)  # white border he needs to see round the black square
    draw.rectangle((left - edge, top - edge, left + px(MARKER_MM) + edge, top + px(MARKER_MM) + edge), outline=190)
    draw.text((left - edge, top - edge - 60), "THIS WAY UP", fill=120, font=font)
    draw.text((px(30), px(150)), "Print at 100% / Actual size, not 'Fit to page'.\n"
              "The black square must measure 5.0 cm across.\nCut along the grey line.", fill=0, font=font)
    page.save(path, resolution=dpi)


def make_detector() -> cv2.aruco.ArucoDetector:
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    return cv2.aruco.ArucoDetector(DICTIONARY, params)


def find_marker(gray: np.ndarray, matrix: np.ndarray, detector) -> tuple[float, float, float] | None:
    """Where the marker is from the camera: mm ahead, mm to his right, and degrees it is turned from facing him."""
    corners, ids, _ = detector.detectMarkers(gray)
    if ids is None or MARKER_ID not in ids:
        return None
    seen = corners[list(ids.flatten()).index(MARKER_ID)].reshape(4, 1, 2)
    h = MARKER_MM / 2
    square = np.array([[-h, h, 0], [h, h, 0], [h, -h, 0], [-h, -h, 0]], dtype=np.float32)
    ok, turn, place = cv2.solvePnP(square, seen, matrix, None, flags=cv2.SOLVEPNP_IPPE_SQUARE)
    if not ok:
        return None
    facing = cv2.Rodrigues(turn)[0][:, 2]  # the marker's own outward direction, in camera terms
    return float(place[2, 0]), float(place[0, 0]), math.degrees(math.atan2(facing[0], -facing[2]))


SAME_MM = 15  # two readings of the logo this near each other are of the same thing


def find_charger(gray: np.ndarray, matrix: np.ndarray, _=None, before: tuple | None = None) -> tuple[float, float, float] | None:
    """The same three numbers, from the logo on the charger. before: what the last picture gave, if he has been still since."""
    found = find_logo(gray)
    if found is None:
        return None
    if before:
        place = locate(found[0], matrix)
        if math.dist(place[:2], before[:2]) < SAME_MM:
            return place  # the same thing as last time, and that was no block. Checking again takes as long as finding it
    if block_not_logo(gray, found[0]):  # with a block in front of his charger he thought he was 10 cm from where he was
        return None
    middle = found[0].mean(axis=0)
    for block in find_blocks(gray, matrix):  # a block's symbol looks a bit like it
        across, down = block["quad"].mean(axis=0) - middle
        size = np.ptp(block["quad"][:, 1])
        # Or the block on top of that one, 1.5 of its symbols higher: he took one for his charger and lost his place (r127)
        if math.hypot(across, down) < 15 or abs(across) < size and 0 < down < 2.5 * size:
            return None
    return locate(found[0], matrix)


def camera_matrix(cli, width: int) -> np.ndarray:
    """His own factory calibration, scaled to the size of the picture."""
    matrix = cli.camera_config.get_camera_matrix()
    scale = width / 320 if matrix[0, 2] < 240 else width / 640
    matrix[:2] *= scale
    return matrix


def scrambled(gray: np.ndarray) -> bool:
    """Some pictures arrive as rows of stripes (seen), far rougher downwards than across."""
    rows = gray.astype(int)
    return np.abs(np.diff(rows, axis=0)).mean() > 2.5 * np.abs(np.diff(rows, axis=1)).mean() + 1


class Eyes:
    """His camera, for scripts that need to look at the charger's logo while he stands still."""

    def __init__(self, cli):
        self.cli, self.latest, self.last, self.matrix = cli, None, None, None
        self.looks, self.summary = 0, ""
        PICTURES.mkdir(exist_ok=True)
        for old in PICTURES.glob("look_*.png"):
            old.unlink()
        cli.add_handler(pycozmo.event.EvtNewRawCameraImage, self.on_image)
        cli.enable_camera()

    def on_image(self, _, image) -> None:
        self.latest = image

    def save(self) -> None:
        if self.last:
            self.last.save(HERE / "camera_check.png")

    def look(self, count: int = 8, seconds: float = 4.0, wait: float = 0.4) -> tuple[float, float, float] | None:
        """The middle of several fresh readings (mm ahead, mm to his right, degrees), or None if it isn't clear."""
        time.sleep(wait)  # let any picture taken while moving go by
        self.latest, readings, start, pictures, bad = None, [], time.monotonic(), 0, 0
        while len(readings) < count and time.monotonic() - start < seconds:
            if not readings and pictures >= 8 and time.monotonic() - start > 1.5:
                break  # nothing there at all (a slow Wi-Fi moment isn't the same thing, so count pictures)
            image, self.latest = self.latest, None
            self.last = image or self.last
            if image is None or self.cli.camera_config is None:
                time.sleep(0.02)
                continue
            if self.matrix is None:
                self.matrix = camera_matrix(self.cli, image.width)
            gray = np.array(image.convert("L"))
            if scrambled(gray):
                bad += 1
                if bad == 4:  # try starting the camera afresh
                    self.cli.enable_camera(False)
                    time.sleep(0.3)
                    self.cli.enable_camera()
                    self.latest, start = None, time.monotonic()
                continue
            pictures += 1
            found = find_charger(gray, self.matrix, before=readings[-1] if readings else None)
            if found:
                readings.append(found)
        self.looks += 1
        self.summary = f"logo in {len(readings)} of {pictures} pictures, {bad} scrambled"
        if pictures or bad:
            self.last.save(PICTURES / f"look_{self.looks:02d}_{len(readings)}_of_{pictures}.png")
        return tuple(float(v) for v in np.median(readings, axis=0)) if len(readings) >= count / 2 else None


def main() -> int:
    if "--print" in sys.argv:
        make_pdf(HERE / "marker.pdf")
        print("Made marker.pdf. Print it at 100% / Actual size.")
        return 0
    printed = "--printed" in sys.argv
    find, name = (find_marker, "marker") if printed else (find_charger, "logo")
    numbers = [a for a in sys.argv[1:] if not a.startswith("--")]
    seconds = float(numbers[0]) if numbers else 40
    if not on_cozmo_network():
        print("FAIL: this PC is not on Cozmo's Wi-Fi.")
        return 2
    pictures, readings, recent, latest = 0, [], [], [None]
    try:
        with talking_lock(wait=10), robot() as cli:
            cli.add_handler(pycozmo.event.EvtNewRawCameraImage, lambda _, im: latest.__setitem__(0, im))
            cli.set_lift_height(32.0)
            cli.set_head_angle(HEAD_ANGLE, max_speed=3.0)
            cli.enable_camera()
            detector = make_detector()
            end = time.monotonic() + 5
            while (cli.camera_config is None or latest[0] is None) and time.monotonic() < end:
                time.sleep(0.05)
            if latest[0] is None or cli.camera_config is None:
                print("FAIL: no " + ("pictures from his camera." if latest[0] is None else "camera calibration."))
                return 1
            matrix = camera_matrix(cli, latest[0].width)
            print(f"Camera on, {latest[0].width} x {latest[0].height}. Wheels are off.", flush=True)
            end, shown, image = time.monotonic() + seconds, 0.0, latest[0]
            while time.monotonic() < end:
                if latest[0] is None:
                    time.sleep(0.02)
                    continue
                image, latest[0] = latest[0], None
                pictures += 1
                found = find(np.array(image.convert("L")), matrix, detector)
                if found:
                    readings.append(found)
                    recent.append(found)
                if time.monotonic() - shown > 1:
                    shown = time.monotonic()
                    if recent:  # the middle of the last second's readings, and how much the angle jumped about
                        ahead, across, turned = np.median(recent, axis=0)
                        spread = np.ptp([r[2] for r in recent])
                        side = "right" if across > 0 else "left"
                        print(f"{name} {ahead / 10:.1f} cm ahead, {abs(across) / 10:.1f} cm to his {side}, turned "
                              f"{turned:.0f} degrees (spread {spread:.0f}, {len(recent)} readings)", flush=True)
                    else:
                        print(f"no {name}", flush=True)
                    recent = []
            image.save(HERE / "camera_check.png")
            cli.enable_camera(False)
    except OSError:
        print("FAIL: Cozmo is busy. Close the listener first.")
        return 3
    except pycozmo.exception.PyCozmoException as e:
        print(f"FAIL: {e}")
        return 1
    print(f"Pictures: {pictures}, with the {name}: {len(readings)}")
    if readings:
        ahead = [r[0] / 10 for r in readings]
        print(f"Seen from {min(ahead):.0f} to {max(ahead):.0f} cm away")
    return 0 if readings else 1


if __name__ == "__main__":
    sys.exit(main())
