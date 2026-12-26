"""Find Cozmo's blocks in a camera picture by the symbol on their sides. No robot code here.

The symbols were learned from the owner's pictures and are kept in models/block_symbols.npz.
Relearn:  .venv\\Scripts\\python.exe block_finder.py --learn     (from block_pictures/)
"""

import math
import sys
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import least_squares

from charger_logo import even_light, one_at_a_time, outlines, warp

HERE = Path(__file__).resolve().parent
SYMBOLS = HERE / "models" / "block_symbols.npz"
SIDE = 48  # symbols are compared at this many pixels square
FRAME_MM = 26.0  # the dark frame round the symbol; the block itself is 45 mm
BLOCK_MM = 45.0
PANEL = 1.22  # the frame's size against the light panel inside it
LOGO = 0  # the charger's logo is learned under this number, so it isn't taken for a block
TOP_ROW = 0.72  # searching starts this far down to the middle of the picture
TOP_MATCH = 0.68  # the same for a block standing on another
MIN_MATCH = 0.74  # how alike it must look, 0 to 1
NEAREST, FURTHEST = 40, 450  # mm from the camera
# With his head level (0 degrees), a symbol on a block on the desk is this far below the middle of the picture, in mm:
# DROP - RISE * ahead. Worked out from the owner's pictures at about 17 and 35 cm.
DROP, RISE = 20.0, 0.061
USUAL = np.float64([[289, 0, 160], [0, 285, 120], [0, 0, 1]])  # his camera, near enough for learning
SQUARE = np.float32([[0, 0], [SIDE, 0], [SIDE, SIDE], [0, SIDE]])


def flatten(gray: np.ndarray, quad: np.ndarray) -> np.ndarray:
    return warp(gray, cv2.getPerspectiveTransform(SQUARE, quad.astype(np.float32)), (SIDE, SIDE))


def size(quad: np.ndarray) -> tuple[float, float]:
    """Width and height in pixels."""
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = quad.tolist()
    return ((math.hypot(bx - ax, by - ay) + math.hypot(cx - dx, cy - dy)) / 2,
            (math.hypot(dx - ax, dy - ay) + math.hypot(cx - bx, cy - by)) / 2)


def candidates(gray: np.ndarray, matrix: np.ndarray = USUAL, floor: float = 0.0):
    """Shapes that could be a symbol's dark frame, flattened. Seen from an angle it gets narrow.

    Each outline is also taken as the light panel inside the frame: in shadow, that is often all that stands out.
    Cheap checks come first, as most outlines are of other things.
    """
    seen = []
    top = 0 if floor else int(matrix[1, 2] * TOP_ROW)  # a block on the desk is never higher in the picture than this
    for outline in outlines(gray[top:]):
        outline = outline + (0, top)
        middle = outline.mean(axis=0)
        for quad, inner in ((outline, False), (middle + (outline - middle) * PANEL, True)):
            width, height = size(quad)
            if height < 9 or not 0.3 < width / height < 1.3 or on_desk(quad, height, matrix, 4, floor) is None:
                continue
            if inner:
                if quad.min() < 1 or quad[:, 0].max() > gray.shape[1] - 2 or quad[:, 1].max() > gray.shape[0] - 2:
                    continue
                if any(np.abs(quad - other).max() < 2.5 for other in seen):
                    continue  # the frame itself was seen too
                quad = sharpen(gray, quad)
                width, height = size(quad)
            if any(np.abs(quad - other).max() < 1.0 for other in seen):
                continue
            seen.append(quad)
            flat = flatten(gray, quad)
            edge = (flat[2:5].mean() + flat[-5:-2].mean() + flat[:, 2:5].mean() + flat[:, -5:-2].mean()) / 4
            if edge < flat[8:-8, 8:-8].mean() - 12:  # a dark frame round a lighter middle
                yield quad, height, flat


def on_desk(quad: np.ndarray, height: float, matrix: np.ndarray, extra: float = 0.0, floor: float = 0.0) -> tuple[float, float] | None:
    """Where a symbol is (mm ahead and to his right), or None if it couldn't be on a block standing on the desk, or this many mm above it."""
    ahead = matrix[1, 1] * FRAME_MM / height
    x, y = quad.mean(axis=0)
    below = (y - matrix[1, 2]) / matrix[1, 1] * ahead
    if not NEAREST <= ahead <= FURTHEST or abs(below - (DROP - floor - RISE * ahead)) > 9 + extra + 0.09 * ahead:  # his head can point 3 degrees off what he says
        return None
    return ahead, (x - matrix[0, 2]) / matrix[0, 0] * ahead


def sharpen(gray: np.ndarray, quad: np.ndarray) -> np.ndarray:
    """The same four corners to a fraction of a pixel: a straight line fitted along each edge of the dark frame."""
    smooth = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 0.8)
    middle, lines = quad.mean(axis=0), []
    steps = np.arange(-3, 3.01, 0.25)
    for a, b in zip(quad, np.roll(quad, -1, axis=0)):
        if np.linalg.norm(b - a) < 3:
            return quad
        along = (b - a) / np.linalg.norm(b - a)
        out = np.array([along[1], -along[0]])
        if np.dot((a + b) / 2 - middle, out) < 0:
            out = -out
        spots = a + (b - a) * np.linspace(0.2, 0.8, 25)[:, None]
        grid = (spots[:, None] + steps[None, :, None] * out).astype(np.float32)
        rise = np.diff(cv2.remap(smooth, grid[..., 0], grid[..., 1], cv2.INTER_LINEAR), axis=1)  # dark frame, lighter block
        weight = np.clip(rise, 0, None) ** 2
        sure = weight.sum(axis=1) > 1e-3
        if sure.sum() < 10:
            return quad
        at = (weight * (steps[:-1] + 0.125)).sum(axis=1)[sure] / weight.sum(axis=1)[sure]
        points = (spots[sure] + at[:, None] * out).astype(np.float32)
        vx, vy, px, py = cv2.fitLine(points, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        lines.append((-vy, vx, -vy * px + vx * py))
    corners = []
    for one, two in zip([lines[-1]] + lines[:-1], lines):  # each corner is where two edges meet
        both = np.array([one[:2], two[:2]])
        if abs(np.linalg.det(both)) < 0.2:
            return quad
        corners.append(np.linalg.solve(both, [one[2], two[2]]))
    corners = np.array(corners)
    return corners if np.abs(corners - quad).max() < 5 else quad


def turned(quad: np.ndarray, matrix: np.ndarray) -> float:
    """How far a block's face is turned from square on to the camera, in radians, as for the charger's logo."""
    fx, fy, cx, cy = matrix[0, 0], matrix[1, 1], matrix[0, 2], matrix[1, 2]
    px, py = np.array([-1, 1, 1, -1]) * FRAME_MM / 2, np.array([-1, -1, 1, 1]) * FRAME_MM / 2
    height = (np.linalg.norm(quad[3] - quad[0]) + np.linalg.norm(quad[2] - quad[1])) / 2
    z0 = fy * FRAME_MM / height
    middle = quad.mean(axis=0)

    def off(p):
        x, y, z, yaw = p
        X, Z = x + px * np.cos(yaw), z + px * np.sin(yaw)
        return np.stack([fx * X / Z + cx - quad[:, 0], fy * (y + py) / Z + cy - quad[:, 1]], 1).ravel()

    start = [(middle[0] - cx) * z0 / fx, (middle[1] - cy) * z0 / fy, z0]
    fits = [least_squares(off, start + [yaw], x_scale=[10, 10, 50, .3]) for yaw in (-0.5, 0.5)]
    return float(min(fits, key=lambda f: f.cost).x[3])


def even(flat: np.ndarray) -> np.ndarray:
    """Softened, with the average taken off, and scaled, so that multiplying two of them says how alike they are."""
    soft = cv2.GaussianBlur(flat, (0, 0), 1.5).astype(np.float32).ravel()
    soft -= soft.mean()
    return soft / (np.linalg.norm(soft) + 1e-6)


def load() -> tuple[list[tuple[int, int]], np.ndarray]:
    """Every learned view, each way up: (number, quarter turns) for each row of the table."""
    with np.load(SYMBOLS) as saved:
        views = [((int(n), turn), even(np.rot90(s, turn).copy())) for n, s in zip(saved["numbers"], saved["symbols"])
                 for turn in range(4)]
    return [v[0] for v in views], np.stack([v[1] for v in views])


def barred() -> list[bool]:
    """Whether each row of load()'s table is a symbol with a bar. Those sides have deep slots for his lift. The others are nearly
    flat there, and over the first 23 lifts he got 7 of 16 from a side with a bar and 1 of 7 from one without."""
    with np.load(SYMBOLS) as saved:
        return [bool(b) for b in saved["bars"] for _ in range(4)]


def bar_sides(names, table) -> list[str]:
    """Where each row's symbol has its bar: "top", "bottom", "left", "right", or "" for none.

    The bar is at the edge away from the block's light. On its side, the face the bar points to is the underneath, with screws.
    """
    sides = []
    with np.load(SYMBOLS) as saved:
        bars = {row.tobytes(): bool(b) for row, b in zip(load()[1], (b for b in saved["bars"] for _ in range(4)))}
    for row in table:
        if not bars.get(row.tobytes()):
            sides.append("")
            continue
        middle = row.reshape(48, 48)[8:40, 8:40]
        dark = {"top": middle[:6], "bottom": middle[-6:], "left": middle[:, :6], "right": middle[:, -6:]}
        sides.append(min(dark, key=lambda side: dark[side].mean()))
    return sides


@one_at_a_time
def levelled(gray: np.ndarray, matrix: np.ndarray, up: float) -> np.ndarray:
    """The picture he'd have with his head level, from one taken with it tilted up by a small angle (radians)."""
    c, s = math.cos(up), math.sin(up)
    turn = np.float64([[1, 0, 0], [0, c, -s], [0, s, c]])
    deeper = int(max(0.0, -up) * matrix[1, 1] * 1.3)  # looking down shows more below
    return cv2.warpPerspective(gray, matrix @ turn @ np.linalg.inv(matrix), (gray.shape[1], gray.shape[0] + deeper),
                               borderMode=cv2.BORDER_REPLICATE)


CLEARLY = 0.03  # how much better than any other block or the logo it must match. From 25 cm he took 3 for 2 by 0.00 to 0.02 (r60)


@one_at_a_time
def block_shapes(gray: np.ndarray, matrix: np.ndarray, symbols=None) -> list[tuple[float, float]]:
    """Anything that looks like a block, whichever one it is: mm ahead of the camera and mm to his right. The charger's logo
    doesn't count. In 155 of his pictures everything over 0.6 was a real block, even those he couldn't tell apart."""
    names, table = symbols or load()
    found = []
    for quad, height, flat in candidates(even_light(gray), matrix):
        place = on_desk(quad, height, matrix)
        if place is not None:
            alike = table @ even(flat)
            best = int(alike.argmax())
            if alike[best] >= 0.6 and names[best][0] != LOGO:
                found.append((float(place[0]), float(place[1])))
    return found


@one_at_a_time
def find_blocks(gray: np.ndarray, matrix: np.ndarray, symbols=None, clearly: float = CLEARLY, floor: float = 0.0) -> list[dict]:
    """Blocks in a picture taken with his head level, nearest first: number, match, mm ahead of the camera and mm to his right.

    With floor=BLOCK_MM, those that stand on another block, however they are turned on it."""
    names, table = symbols or load()
    found = {}
    for quad, height, flat in candidates(even_light(gray), matrix, floor):
        place = on_desk(quad, height, matrix, 0.0, floor)
        if place is None or quad[:, 0].min() < 4 or quad[:, 0].max() > gray.shape[1] - 5:
            continue  # cut off by the side of the picture, one symbol can pass for another (r21: block 1 taken for 2)
        alike = table @ even(flat)
        best = int(alike.argmax())
        match, (number, way_up) = float(alike[best]), names[best]
        if match < MIN_MATCH or number == LOGO:
            continue
        if match - max(float(a) for a, name in zip(alike, names) if name[0] != number) < clearly:
            continue  # too close to call, so he waits for a better look
        block = dict(number=number, match=match, ahead=place[0], across=place[1], quad=quad, way_up=way_up, row=best)
        if number not in found or match > found[number]["match"]:
            found[number] = block
    for block in found.values():
        block["turned"] = turned(sharpen(gray, block["quad"]), matrix)
        below = (block["quad"][:, 1].mean() - matrix[1, 2]) / matrix[1, 1] * block["ahead"]
        # How much lower it looks than it should, as an angle: his head points this much higher than he thinks.
        block["low"] = math.atan((below - (DROP - floor - RISE * block["ahead"])) / block["ahead"])
    # The two symbols are alike, so one block mustn't be reported as both.
    kept = []
    for b in sorted(found.values(), key=lambda b: -b["match"]):
        if all(math.hypot(b["ahead"] - k["ahead"], b["across"] - k["across"]) > BLOCK_MM * 0.8 for k in kept):
            kept.append(b)
    return sorted(kept, key=lambda b: b["ahead"])


@one_at_a_time
def block_not_logo(gray: np.ndarray, corners: np.ndarray) -> bool:
    """Whether what was taken for the charger's logo is a block's symbol. Works however his head is tilted, unlike find_blocks().

    Tried on saved pictures: 62 of 62 real logos kept, 63 of 63 blocks refused."""
    names, table = load()
    logo = np.array([name[0] == LOGO for name in names])
    gray, middle, tall = even_light(gray), corners.mean(axis=0), np.ptp(corners[:, 1])
    reach, room = max(8, tall / 2), int(max(24, 1.6 * tall))
    left, top = max(0, int(middle[0]) - room), max(0, int(middle[1]) - room)  # only the part round it, which is far quicker
    best = (0.0, 0.0)  # as a block, as the logo
    for outline in outlines(gray[top:int(middle[1]) + room, left:int(middle[0]) + room]):
        outline = outline + (left, top)
        centre = outline.mean(axis=0)
        if math.hypot(*(centre - middle)) > reach:
            continue
        for quad in (outline, centre + (outline - centre) * PANEL):
            width, height = size(quad)
            if height >= 9 and 0.3 < width / height < 1.6:
                alike = table @ even(flatten(gray, quad))
                best = max(best, (float(alike[~logo].max()), float(alike[logo].max())), key=max)
    return best[0] > best[1]


@one_at_a_time
def on_top(gray: np.ndarray, matrix: np.ndarray, block: dict, symbols=None) -> int | None:
    """The number of the block standing on top of this one, or None. Its symbol would be one block higher in the picture."""
    names, table = symbols or load()
    gray, up = even_light(gray), BLOCK_MM / block["ahead"] * matrix[1, 1]
    best, number = 0.0, None
    middle = block["quad"].mean(axis=0)
    for grow in (1.0, 1.08):  # it's a little nearer his camera's height, so it can look bigger
        for dx in range(-18, 19, 3):
            for dy in range(-12, 13, 3):
                quad = middle + (block["quad"] - middle) * grow + (dx * up / 100, dy * up / 100 - up)
                if quad.min() < 1 or quad[:, 0].max() > gray.shape[1] - 2:
                    continue
                flat = flatten(gray, quad)
                edge = (flat[2:5].mean() + flat[-5:-2].mean() + flat[:, 2:5].mean() + flat[:, -5:-2].mean()) / 4
                if edge > flat[8:-8, 8:-8].mean() - 12:
                    continue
                alike = table @ even(flat)
                at = int(alike.argmax())
                if alike[at] > best and names[at][0] not in (LOGO, block["number"]):
                    best, number = float(alike[at]), names[at][0]
    return number if best > TOP_MATCH else None


@one_at_a_time
def on_top_raw(gray: np.ndarray, matrix: np.ndarray, block: dict, up: float, symbols=None) -> int | None:
    """on_top() in the picture as he took it, with his head tilted up by this much. The block is as found in the levelled one."""
    quad = block["quad"] + np.array([0.0, math.tan(up) * matrix[1, 1]])
    return on_top(gray, matrix, dict(block, quad=quad.astype(np.float32)), symbols)


@one_at_a_time
def top_shift(gray: np.ndarray, matrix: np.ndarray, block: dict, number: int, symbols=None) -> float | None:
    """How many mm to his right of the bottom block's middle the top one stands, or None if he can't see it well.

    About -1 for a neat stack (measured on 13 real pictures).
    """
    names, table = symbols or load()
    rows = [i for i, n in enumerate(names) if n[0] == number]
    gray, up = even_light(gray), BLOCK_MM / block["ahead"] * matrix[1, 1]
    middle, best, shift = block["quad"].mean(axis=0), TOP_MATCH, None
    for grow in (0.97, 1.03):
        for dx in range(-26, 27, 2):
            for dy in (-9, -6, -3, 0):
                quad = (middle + (block["quad"] - middle) * grow + (dx * up / 100, dy * up / 100 - up)).astype(np.float32)
                if quad.min() < 1 or quad[:, 0].max() > gray.shape[1] - 2:
                    continue
                match = float((table[rows] @ even(flatten(gray, quad))).max())
                if match > best:
                    best, shift = match, dx * BLOCK_MM / 100
    return shift


@one_at_a_time
def top_place(gray: np.ndarray, matrix: np.ndarray, block: dict, number: int, up: float, symbols=None) -> tuple[float, float] | None:
    """Where the top block stands against the bottom one: mm to his right, and mm nearer to him. None if he can't tell.

    Works in the picture as he took it, with his head tilted up by this much, as levelling can push the top one off it (r104).
    Its face is measured by itself, going by how much bigger it looks. 12 pictures of neat stacks gave 2 to 5 nearer.
    """
    names, table = symbols or load()
    rows = [i for i, n in enumerate(names) if n[0] == number]
    light, size_up = even_light(gray), BLOCK_MM / block["ahead"] * matrix[1, 1]
    bottom = (block["quad"] + np.array([0.0, math.tan(up) * matrix[1, 1]])).astype(np.float32)
    middle, best, found = bottom.mean(axis=0), TOP_MATCH, None
    for grow in (0.94, 1.0, 1.06, 1.12):
        for dx in range(-26, 27, 2):
            for dy in (-12, -9, -6, -3, 0, 3):
                quad = (middle + (bottom - middle) * grow + (dx * size_up / 100, dy * size_up / 100 - size_up)).astype(np.float32)
                if quad.min() < 1 or quad[:, 0].max() > gray.shape[1] - 2:
                    continue
                match = float((table[rows] @ even(flatten(light, quad))).max())
                if match > best:
                    best, found = match, quad
    if found is None:
        return None
    top, bottom = sharpen(gray, found), sharpen(gray, bottom)
    (tw, th), (bw, bh) = size(top), size(bottom)
    nearer = block["ahead"] * (1 - (bw / tw + bh / th) / 2) - BLOCK_MM * math.sin(up)  # tilted up, the top one looks nearer than it is
    return float((top - bottom)[:, 0].mean() / size_up * BLOCK_MM), float(nearer)


def learn(pictures: list[Path]) -> list[tuple[int, np.ndarray]]:
    """Take the symbols from pictures called block1_... and so on, both sides of the turned ones.

    A block's real symbol is the shape that turns up in the most of its pictures. The rest have to look like it: other
    things in the background once got learned as blocks, and then he saw blocks everywhere.
    """
    shapes = {}  # number -> (picture, x, flat, each way up)
    for path in pictures:
        gray = even_light(cv2.imread(str(path), cv2.IMREAD_GRAYSCALE))
        for quad, height, flat in sorted(candidates(gray), key=lambda c: -c[1]):
            if height > 35 and on_desk(quad, height, USUAL):
                ways = np.stack([even(np.rot90(flat, turn).copy()) for turn in range(4)])
                shapes.setdefault(int(path.name[5]), []).append((path, float(quad[:, 0].mean()), flat, ways))
    symbols = []
    for number, group in shapes.items():
        def likeness(one, other) -> float:
            return float((other[3] @ one[3][0]).max())

        def support(one) -> float:
            best = {}
            for other in group:
                if other[0] != one[0]:
                    best[other[0]] = max(best.get(other[0], 0.0), likeness(one, other))
            return sum(best.values())

        real, taken = max(group, key=support), []
        for shape in group:
            if likeness(real, shape) > 0.6 and all(p != shape[0] or abs(x - shape[1]) > 15 for p, x in taken):
                taken.append((shape[0], shape[1]))
                symbols.append((number, shape[2]))
    return symbols



@one_at_a_time
def askew(gray) -> bool:
    """Whether a block hangs askew in front of his camera: two long straight edges at right angles, both well off level."""
    soft = np.log1p(cv2.GaussianBlur(gray, (0, 0), 2.0).astype(np.float32))
    soft = cv2.normalize(soft, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    lines = cv2.HoughLinesP(cv2.Canny(soft, 15, 40), 1, np.pi / 180, 35, minLineLength=70, maxLineGap=8)
    if lines is None:
        return False
    ways = [math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180 for x1, y1, x2, y2 in lines.reshape(-1, 4).tolist()]
    ways = [a for a in ways if 12 <= a % 90 <= 78]
    return any(abs(abs(a - b) - 90) < 9 for a in ways for b in ways)


if __name__ == "__main__" and "--learn" in sys.argv:
    # --learn 3 learns block 3 and leaves the others as they are.
    which = [int(a) for a in sys.argv if a.isdigit()] or [1, 2, 3]
    folder = HERE / "block_pictures"
    got = learn([p for n in which for kind in ("near", "turned") for p in sorted(folder.glob(f"block{n}_{kind}_*.png"))])
    with np.load(SYMBOLS) as saved:
        kept = [(int(n), s) for n, s in zip(saved["numbers"], saved["symbols"]) if int(n) not in {g[0] for g in got}]
    np.savez_compressed(SYMBOLS, numbers=[n for n, _ in kept + got], symbols=[s for _, s in kept + got])
    print("Learned " + (", ".join(f"{sum(g[0] == n for g in got)} views of block {n}" for n in sorted({g[0] for g in got})) or "nothing"))


@one_at_a_time
def frame_near(gray: np.ndarray, matrix: np.ndarray, ahead: float, up: float = 0.0) -> tuple[float, float, float] | None:
    """Close up, when his picture cuts off the bottom of a symbol: mm its dark frame is to his right, mm ahead, and how clear it is.

    Looks for the frame's top bar and two sides, at about this distance. None if it isn't clear.
    """
    f, soft = matrix[0, 0], cv2.GaussianBlur(gray[:, :320].astype(np.float32), (0, 0), 1.5)
    soft = np.log(np.maximum(soft, 6.0))  # so a side in shadow counts as much as one in his headlight's glare (r73, r76)
    front = soft[90:, 30:290]  # the block itself, not a bright lamp behind it (r88)
    soft = soft / max(0.5, float(np.percentile(front, 90) - np.percentile(front, 5)))
    rows, cols = soft.shape
    total = np.pad(np.cumsum(np.cumsum(soft, 0), 1), ((1, 0), (1, 0)))

    def mean(x0, x1, y0, y1):
        x0, x1, y0, y1 = (int(round(v)) for v in (x0, x1, y0, y1))
        x0, x1, y0, y1 = max(0, x0), min(cols, x1), max(0, y0), min(rows, y1)
        if x1 - x0 < 2 or y1 - y0 < 2:
            return None
        return (total[y1, x1] - total[y0, x1] - total[y1, x0] + total[y0, x0]) / ((x1 - x0) * (y1 - y0))

    def score(near, top, left) -> float:
        size = FRAME_MM * f / near
        bar, right, low = size * 0.1, left + size, min(rows, top + size * 0.85)
        dark = [mean(left + bar * 0.2, left + bar * 0.8, top + bar * 1.5, low), mean(right - bar * 0.8, right - bar * 0.2, top + bar * 1.5, low),
                mean(left + bar * 1.5, right - bar * 1.5, top + bar * 0.2, top + bar * 0.8)]
        light = [mean(left - bar * 0.7, left - bar * 0.15, top + bar, low), mean(right + bar * 0.15, right + bar * 0.7, top + bar, low),
                 mean(left + bar * 1.2, left + bar * 1.8, top + bar * 1.6, low), mean(right - bar * 1.8, right - bar * 1.2, top + bar * 1.6, low),
                 mean(left + bar * 1.5, right - bar * 1.5, top - bar * 0.7, top - bar * 0.15)]
        if any(d is None for d in dark) or sum(v is None for v in light) > 1:
            return -1.0
        # Each light part against the dark bar beside it, as his headlight lights them unevenly. The worst one is let off in the
        # dark, half: the outside of a block can be in shadow or washed out (r73, r76).
        steps = sorted(v - dark[bar] for v, bar in zip(light, (0, 1, 0, 1, 2)) if v is not None)
        return float((steps[0] + 3 * steps[1]) / 4 if steps[0] > -0.05 else -1.0)

    def means(x0, x1, y0, y1):
        """mean() for many places at once. NaN where it would be None."""
        x0, x1, y0, y1 = (np.rint(v).astype(int) for v in np.broadcast_arrays(x0, x1, y0, y1))
        x0, x1, y0, y1 = np.maximum(0, x0), np.minimum(cols, x1), np.maximum(0, y0), np.minimum(rows, y1)
        bad = (x1 - x0 < 2) | (y1 - y0 < 2)
        x0, x1, y0, y1 = (np.where(bad, 0, v) for v in (x0, x1, y0, y1))
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where(bad, np.nan, (total[y1, x1] - total[y0, x1] - total[y1, x0] + total[y0, x0]) / ((x1 - x0) * (y1 - y0)))

    def scores(near, top, left):
        """score() for every top and left at one distance: the same sums, about 50 times as fast."""
        size = FRAME_MM * f / near
        bar, right, low = size * 0.1, left + size, np.minimum(rows, top + size * 0.85)
        dark = np.stack([means(left + bar * 0.2, left + bar * 0.8, top + bar * 1.5, low), means(right - bar * 0.8, right - bar * 0.2, top + bar * 1.5, low),
                         means(left + bar * 1.5, right - bar * 1.5, top + bar * 0.2, top + bar * 0.8)])
        light = np.stack([means(left - bar * 0.7, left - bar * 0.15, top + bar, low), means(right + bar * 0.15, right + bar * 0.7, top + bar, low),
                          means(left + bar * 1.2, left + bar * 1.8, top + bar * 1.6, low), means(right - bar * 1.8, right - bar * 1.2, top + bar * 1.6, low),
                          means(left + bar * 1.5, right - bar * 1.5, top - bar * 0.7, top - bar * 0.15)])
        steps = np.sort(light - dark[[0, 1, 0, 1, 2]], axis=0)  # NaN sorts to the end
        with np.errstate(invalid="ignore"):
            bad = np.isnan(dark).any(0) | (np.isnan(light).sum(0) > 1) | ~(steps[0] > -0.05)
        return np.where(bad, -1.0, (steps[0] + 3 * steps[1]) / 4)

    tries = []
    for near in np.arange(ahead - 9, ahead + 21, 3.0):
        tops = np.arange(20, int(rows - 0.35 * FRAME_MM * f / near), 6)
        lefts = np.arange(-0.3 * FRAME_MM * f / near, cols - 0.7 * FRAME_MM * f / near, 5)
        if len(tops) and len(lefts):
            got = scores(near, tops[:, None].astype(float), lefts[None, :])
            for k in np.argsort(got, axis=None)[-12:]:
                i, j = np.unravel_index(k, got.shape)
                tries.append((float(got[i, j]), near, int(tops[i]), float(lefts[j])))
    best = None
    for _, near, top, left in sorted(tries, reverse=True)[:10]:  # the likeliest places, then closer in on each
        for step in ((1.5, 3, 2.5), (0.8, 1.5, 1.2), (0.4, 1, 0.6)):
            _, near, top, left = max((score(near + a * step[0], top + b * step[1], left + c * step[2]), near + a * step[0], top + b * step[1], left + c * step[2])
                                     for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1))
        here = score(near, top, left)
        if best is None or here > best[0]:
            best = (here, left + FRAME_MM * f / near / 2, near)
    if best is None or best[0] < 0.24:
        return None
    return (best[1] - matrix[0, 2]) / f * best[2], best[2], best[0]
