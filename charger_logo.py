"""Find the battery logo on Cozmo's charger in a camera picture, and work out where it is. No robot code here."""

import functools
import math
import threading

import cv2
import numpy as np
from scipy.optimize import least_squares

# Outer white frame as drawn here. Its real size is REAL_WIDTH_MM; SIZE_FIX scales distances to match.
WIDTH_MM, HEIGHT_MM = 25.0, 19.4
REAL_WIDTH_MM = 31.0  # ruler (31 x 23). An earlier 25 made him read 0.81 mm for each 1 mm he drove
SIZE_FIX = REAL_WIDTH_MM / WIDTH_MM
SCALE = 6  # template pixels per mm
W, H = round(WIDTH_MM * SCALE), round(HEIGHT_MM * SCALE)
MIN_MATCH = 0.75  # how alike it must look, from 0 to 1
RING = (1.35, 1.75, 23.15, 17.7)  # dark ring's outer edge: left, top, right, bottom in mm
PANEL = (3.5, 3.3, 20.85, 16.4)  # white panel inside the ring


SEEING = threading.RLock()


def one_at_a_time(f):
    """Only one thread at a time looks at pictures. Not the cure for the crashes in r115 and r121, see warp(), but it does no harm."""
    @functools.wraps(f)
    def alone(*args, **kwargs):
        with SEEING:
            return f(*args, **kwargs)
    return alone


def warp(gray: np.ndarray, to_picture: np.ndarray, size: tuple[int, int], **more) -> np.ndarray:
    """cv2.warpPerspective(), where to_picture leads from the new picture to the old one, but black for a hopeless shape.

    With one squashed nearly flat, the division in it goes through zero, and OpenCV 5.1 then hangs or ends the program (r115, r121)."""
    wide, high = size
    nothing = np.zeros((high, wide), gray.dtype)
    if not np.isfinite(to_picture).all():
        return nothing
    corners = np.array([[0, 0, 1], [wide, 0, 1], [wide, high, 1], [0, high, 1]], float) @ np.asarray(to_picture, float).T
    below = corners[:, 2]
    if below.min() * below.max() <= 0 or abs(below).min() < 0.02 * abs(below).max():
        return nothing
    x, y = corners[:, 0] / below, corners[:, 1] / below
    if abs(x @ np.roll(y, -1) - y @ np.roll(x, -1)) < 60:  # twice its area in the old picture: all four corners on one line
        return nothing
    return cv2.warpPerspective(gray, to_picture, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, **more)


def draw_logo() -> np.ndarray:
    art = np.full((H, W), 255, np.uint8)

    def box(area, colour, radius=0.0):
        x1, y1, x2, y2 = (round(v * SCALE) for v in area)
        r = round(radius * SCALE)
        cv2.rectangle(art, (x1 + r, y1), (x2 - r, y2), colour, -1)
        cv2.rectangle(art, (x1, y1 + r), (x2, y2 - r), colour, -1)
        for cx in (x1 + r, x2 - r):
            for cy in (y1 + r, y2 - r):
                cv2.circle(art, (cx, cy), r, colour, -1)

    box(RING, 0, 2.5)
    box(PANEL, 255, 1.2)
    box((6.4, 6.8, 16.7, 12.9), 0, 0.8)  # battery
    box((16.7, 8.1, 18.5, 11.9), 60)
    box((7.8, 8.2, 10.3, 11.4), 255)
    box((12.7, 8.2, 15.4, 11.4), 255)
    return art


LOGO = draw_logo()


def corners_of(area) -> np.ndarray:
    x1, y1, x2, y2 = (v * SCALE for v in area)
    return np.float32([[x1, y1], [x2, y1], [x2, y2], [x1, y2]])


FRAME = corners_of((0, 0, WIDTH_MM, HEIGHT_MM))
SHAPES = (FRAME, corners_of(RING), corners_of(PANEL))  # any of these may be the outline that gets spotted


def alike(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a.astype(np.float32) - a.mean(), b.astype(np.float32) - b.mean()
    return float((a * b).sum() / (math.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


def even_light(gray: np.ndarray) -> np.ndarray:
    """Even out shadows. One side of the logo is often darker, which hid it or made it look turned by 10 degrees."""
    g = gray.astype(np.float32)
    middle = cv2.GaussianBlur(g, (0, 0), 12)
    spread = np.sqrt(cv2.GaussianBlur((g - middle) ** 2, (0, 0), 12))
    return np.clip(128 + 50 * (g - middle) / (spread + 3), 0, 255).astype(np.uint8)


def outlines(gray: np.ndarray):
    """Four-sided shapes in the picture, corners in order from the top left."""
    big = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    for block in (21, 41, 81):
        for flip in (cv2.THRESH_BINARY, cv2.THRESH_BINARY_INV):
            mask = cv2.adaptiveThreshold(big, 255, cv2.ADAPTIVE_THRESH_MEAN_C, flip, block, -3 if flip == 0 else 3)
            for contour in cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)[0]:
                x, y, w, h = cv2.boundingRect(contour)
                if w < 20 or h < 20 or not 0.4 < w / h < 2.5 or w > big.shape[1] * 0.7:
                    continue
                hull = cv2.convexHull(contour)
                if cv2.contourArea(hull) < 0.75 * w * h * 0.8:
                    continue
                pts = hull.reshape(-1, 2).astype(np.float32)
                total, diff = pts.sum(1), pts[:, 0] - pts[:, 1]
                quad = np.float32([pts[total.argmin()], pts[diff.argmax()], pts[total.argmax()], pts[diff.argmin()]])
                if cv2.contourArea(quad) > 300:
                    yield (quad - 0.5) / 2


@one_at_a_time
def find_logo(gray: np.ndarray) -> tuple[np.ndarray, float] | None:
    """The four corners of the logo's white frame in the picture, and how alike it looked."""
    gray = even_light(gray)
    best, best_score, tried = None, 0.0, set()
    small_logo = cv2.GaussianBlur(LOGO, (0, 0), SCALE * 0.5)
    for quad in outlines(gray):
        key = tuple((quad / 2).round().astype(int).flatten())
        if key in tried:
            continue
        tried.add(key)
        for shape in SHAPES:
            to_picture = cv2.getPerspectiveTransform(shape, quad)
            seen = warp(gray, to_picture, (W, H))
            score = alike(seen, small_logo)
            if score > best_score:
                best, best_score = to_picture, score
    if best is None or best_score < 0.45:
        return None
    # Slide the drawing over the picture until it fits to a fraction of a pixel.
    pixels = max(np.linalg.norm(cv2.perspectiveTransform(FRAME[None, :2], best)[0][0]
                                - cv2.perspectiveTransform(FRAME[None, :2], best)[0][1]), 1)
    blurred = cv2.GaussianBlur(LOGO, (0, 0), max(W / pixels * 0.6, 0.5))
    try:
        _, best = cv2.findTransformECC(blurred, gray, best.astype(np.float32), cv2.MOTION_HOMOGRAPHY,
                                       (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-5), None, 1)
    except cv2.error:
        return None
    seen = warp(gray, best, (W, H))
    score = alike(seen, blurred)
    corners = cv2.perspectiveTransform(FRAME[None], best)[0]
    if score < MIN_MATCH or not cv2.isContourConvex(corners.astype(np.float32)):
        return None
    wide = np.linalg.norm(corners[1] - corners[0]) + np.linalg.norm(corners[2] - corners[3])
    tall = np.linalg.norm(corners[3] - corners[0]) + np.linalg.norm(corners[2] - corners[1])
    if wide < 0.85 * tall:  # from over 45 degrees to one side, or a block's symbol, which he once took for it
        return None
    return corners, score


@one_at_a_time
def locate(corners: np.ndarray, matrix: np.ndarray) -> tuple[float, float, float]:
    """Where the logo is from the camera: mm ahead, mm to his right, degrees it is turned (0 = facing him).

    Its tilt and exact height are left free, so a small error in its measured shape doesn't look like a turn.
    """
    fx, fy, cx, cy = matrix[0, 0], matrix[1, 1], matrix[0, 2], matrix[1, 2]
    signs = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]], float)
    width = (np.linalg.norm(corners[1] - corners[0]) + np.linalg.norm(corners[2] - corners[3])) / 2
    middle = corners.mean(0)
    z0 = fx * WIDTH_MM / width

    def off(p):
        x, y, z, yaw, tall, roll = p
        px, py = signs[:, 0] * WIDTH_MM / 2, signs[:, 1] * HEIGHT_MM / 2 * tall
        px, py = px * math.cos(roll) - py * math.sin(roll), px * math.sin(roll) + py * math.cos(roll)
        X, Y, Z = x + px * math.cos(yaw), y + py, z + px * math.sin(yaw)
        error = np.stack([fx * X / Z + cx - corners[:, 0], fy * Y / Z + cy - corners[:, 1]], 1).ravel()
        return np.append(error, (tall - 1) * 10)  # its shape is known to a few percent

    start = [(middle[0] - cx) * z0 / fx, (middle[1] - cy) * z0 / fy, z0]
    fits = [least_squares(off, start + [yaw, 1.0, 0.0], x_scale=[10, 10, 50, .3, .05, .1]) for yaw in (-0.3, 0.3)]
    x, _, z, yaw, _, _ = min(fits, key=lambda f: f.cost).x
    return float(z) * SIZE_FIX, float(x) * SIZE_FIX, math.degrees(yaw)


def small_logos() -> list[tuple[int, np.ndarray]]:
    """The logo as it looks from 30 cm or more: tiny, perhaps seen from one side, lit from the top right, its frame often dim."""
    made, inside = [], np.zeros((H, W), bool)
    x1, y1, x2, y2 = (round(v * SCALE) for v in RING)
    inside[y1:y2, x1:x2] = True
    for h in range(14, 27):
        for squeeze in (1.0, 0.85, 0.7):
            w = round(h * WIDTH_MM / HEIGHT_MM * squeeze)
            down, along = np.mgrid[0:1:h * 1j, 0:1:w * 1j]
            lit = [np.ones((h, w)), np.clip(0.75 + (along - down) * 1.5, 0, 1), np.clip(0.5 + (along - down) * 1.5, 0, 1)]
            for frame in (1.0, 0.45):
                if frame < 1 and h < 16:
                    continue  # so small and dim, all sorts of things look like it
                art = LOGO.astype(np.float32)
                art[~inside] *= frame
                art = cv2.resize(art, (w, h), interpolation=cv2.INTER_AREA).astype(float)
                for light in lit if frame == 1 else lit[:2]:
                    b = max(2, h // 6)
                    drawn = np.full((h + 2 * b, w + 2 * b), 30, np.uint8)
                    drawn[b:-b, b:-b] = 30 + (art - 30).clip(0) * light
                    made.append((h, cv2.GaussianBlur(drawn, (0, 0), 0.7)))
    return made


FAR_MATCH = 0.78  # in 150 pictures the real logo scored 0.78 to 0.86 from 40 cm, and everything else 0.77 or less
SMALL = small_logos()
DARK = 13  # half of the picture is darker than this only when he's working by his headlight
GLARE = 60  # then the charger's metal contacts shine far brighter than the logo beside them, so level them off


def dark_logos() -> list[tuple[int, np.ndarray]]:
    """Only the inside of it: by his headlight, a block or a contact beside it is far brighter than its frame."""
    made = []
    for h in range(20, 27):  # smaller ones are beyond his light, and were all something else (r53, r55)
        for squeeze in (1.0, 0.85, 0.7):
            art = cv2.resize(LOGO, (round(h * WIDTH_MM / HEIGHT_MM * squeeze), h), interpolation=cv2.INTER_AREA)
            edge = max(1, round(h * 0.06))
            made.append((h, cv2.GaussianBlur(art[edge:-edge, edge:-edge], (0, 0), 0.7)))
    return made


DARK_MATCH = 0.71  # in 85 dark pictures the real logo scored 0.72 to 0.93 and nothing else over 0.67
IN_THE_DARK = dark_logos()


@one_at_a_time
def find_far(gray: np.ndarray, least: float | None = None) -> tuple[float, float] | None:
    """Where across the picture the logo is when it's too small for find_logo(), and its height, both in pixels.

    Needs his head level enough to have the desk's far side in the middle rows. Good for its direction, not its distance.
    least is the score to ask for, if not the usual one. Lower lets other things in.
    """
    logos, usual = (IN_THE_DARK, DARK_MATCH) if np.median(gray) < DARK else (SMALL, FAR_MATCH)
    least = usual if least is None else least
    if logos is IN_THE_DARK:
        gray = np.minimum(gray, GLARE)
    band, best = cv2.GaussianBlur(gray, (0, 0), 0.6)[110:215], (least, None)
    for h, drawn in logos:
        _, score, _, (x, _) = cv2.minMaxLoc(cv2.matchTemplate(band, drawn, cv2.TM_CCOEFF_NORMED))
        if score >= best[0]:
            best = score, (x + drawn.shape[1] / 2, float(h))
    return best[1]
