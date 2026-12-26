"""Spots a block by its shape: the black corners, the pale uprights and the outline, at the size its distance demands. No robot code here.

block_finder.py goes by the symbol, so half out of his picture, cut off at the bottom or turned away, a block in plain view was no block to him (the
owner asked). This says that a block stands there and roughly where, never which one it is. Lining up and lifting still go by the symbol.

Learned from pictures in which he had read the symbol, some of them cut off on purpose, with everything else in them as what isn't a block. The learned
part is models/block_shape.npz. To learn it again: learn() below.
"""

import math
from pathlib import Path

import cv2
import numpy as np

from charger_logo import one_at_a_time

MODEL = Path(__file__).resolve().parent / "models" / "block_shape.npz"
SIDE = 24  # a window is this many pixels square,
WINDOW_MM = 68.0  # and this wide on the desk: a block turned 45 degrees is 64
ABOVE_MM = 11.0  # of it over the block's top
BLOCK_MM = 45.0
TOP, RISE = 2.5, 0.061  # with his head level, a block's top is TOP + RISE * ahead over the middle of his picture, in mm (as DROP in block_finder.py)
AHEAD = [58.0 * 1.075 ** i for i in range(24)]  # mm from his camera to its front, where to look: 58 to 306
DEAD = 5  # columns at the left of his pictures that are only noise
PAD = 13  # pixels of a window that may be off the side of the picture: a little over half
SURE = 0.97  # how sure it must be, 0 to 1
PLAIN = 14  # levels of grey, out of 255. A window with less light and shade than this shows only the dark


def strip(light: np.ndarray, seen: np.ndarray, matrix: np.ndarray, ahead: float, lower: float = 0.0) -> tuple[np.ndarray, np.ndarray, float, float]:
    """The part of the picture where a block this far off would stand, shrunk so that a window is SIDE pixels, and which of its pixels are in the picture.

    Also how many of its pixels make one mm, and the column of the middle of his picture. lower: how many mm lower than usual to look."""
    per_mm = SIDE / WINDOW_MM
    sx, sy = per_mm * ahead / matrix[0, 0], per_mm * ahead / matrix[1, 1]  # shrunk pixels for each one of the picture
    height, width = light.shape
    wide = int(math.ceil(width * sx)) + 2 * PAD
    top = matrix[1, 2] + matrix[1, 1] * ((-TOP - ABOVE_MM + lower) / ahead - RISE)
    move = np.float32([[sx, 0, PAD], [0, sy, -top * sy]])
    soft = cv2.GaussianBlur(light, (0, 0), max(0.4, 0.42 / sx)) if sx < 1 else light
    return (cv2.warpAffine(soft, move, (wide, SIDE), flags=cv2.INTER_LINEAR), cv2.warpAffine(seen, move, (wide, SIDE), flags=cv2.INTER_NEAREST),
            per_mm, matrix[0, 2] * sx + PAD)


def ready(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    seen = np.ones(gray.shape, np.float32)
    seen[:, :DEAD] = 0
    return np.log(np.maximum(gray, 5)).astype(np.float32), seen


def even(windows: np.ndarray, seen: np.ndarray) -> np.ndarray:
    """Windows as rows, each with its light evened out. What isn't in the picture is 0."""
    windows, seen = windows.reshape(len(windows), -1), seen.reshape(len(seen), -1) > 0.5
    count = np.maximum(seen.sum(1, keepdims=True), 1)
    windows = np.where(seen, windows, 0.0)
    middle = windows.sum(1, keepdims=True) / count
    windows = np.where(seen, windows - middle, 0.0)
    spread = np.sqrt((windows ** 2).sum(1, keepdims=True) / count)
    return (windows / np.maximum(spread, 0.12)).astype(np.float32)


def load() -> list[tuple[np.ndarray, np.ndarray]] | None:
    if not MODEL.exists():
        return None  # then he goes by the symbols alone, as he used to
    with np.load(MODEL) as saved:
        return [(saved[f"w{i}"], saved[f"b{i}"]) for i in range(len(saved.files) // 2)]


def likely(rows: np.ndarray, model) -> np.ndarray:
    for w, b in model[:-1]:
        rows = np.maximum(rows @ w + b, 0.0)
    w, b = model[-1]
    return 1 / (1 + np.exp(-np.clip((rows @ w + b).ravel(), -30, 30)))


def every_window(gray: np.ndarray, matrix: np.ndarray, lower: float = 0.0, step: int = 1):
    """Rows for likely(), and (mm ahead, mm to his right) of the block each would be."""
    light, seen = ready(gray)
    rows, places = [], []
    for ahead in AHEAD:
        part, there, per_mm, middle = strip(light, seen, matrix, ahead, lower)
        look = lambda a: np.lib.stride_tricks.sliding_window_view(a, SIDE, axis=1)[:, ::step].transpose(1, 0, 2)
        windows, inside = look(part), look(there)
        keep = inside.mean((1, 2)) > 0.38
        if not keep.any():
            continue
        rows.append(even(windows[keep], inside[keep]))
        across = (np.arange(0, part.shape[1] - SIDE + 1, step) + SIDE / 2 - middle) / per_mm
        places.append(np.stack([np.full(int(keep.sum()), ahead), across[keep]], 1))
    return np.concatenate(rows), np.concatenate(places)


@one_at_a_time
def find_shapes(gray: np.ndarray, matrix: np.ndarray, model, sure: float = SURE) -> list[tuple[float, float, float]]:
    """Blocks in a picture taken with his head level: (mm from his camera to its front, mm to his right, how sure), surest first."""
    if model is None:
        return []
    rows, places = every_window(gray, matrix)
    score = likely(rows, model)
    found = []
    order = [i for i in np.argsort(-score) if score[i] >= sure]

    def in_the_dark(ahead: float, across: float) -> bool:
        half, middle = matrix[0, 0] * BLOCK_MM / 2 / ahead, matrix[0, 2] + matrix[0, 0] * across / ahead
        top = matrix[1, 2] + matrix[1, 1] * (-TOP / ahead - RISE)
        part = gray[max(0, int(top)):max(0, int(top + 2 * half)), max(DEAD, int(middle - half)):max(0, int(middle + half))]
        return part.size < 20 or float(np.subtract(*np.percentile(part, (95, 5)))) < PLAIN

    for i in order:
        ahead, across = places[i]
        if all(math.hypot((ahead - a) * 0.6, across - c) > 38 for a, c, _ in found):
            near = [j for j in order if abs(places[j][1] - across) < 14 and abs(places[j][0] - ahead) < 0.25 * ahead]
            weight = score[near] ** 8
            ahead, across = (places[near] * weight[:, None]).sum(0) / weight.sum()  # the middle of all that agree
            if not in_the_dark(ahead, across):
                found.append((float(ahead), float(across), float(score[i])))
    # Part of a near block can look like a whole one further off, and one really there would be hidden behind it anyway
    return [f for f in found if not any(n[0] < 0.8 * f[0] and abs(f[1] / f[0] - n[1] / n[0]) < BLOCK_MM / 2 / n[0] for n in found)]


def learn(pictures, matrix: np.ndarray, rounds: int = 3, seed: int = 1, say=print):
    """pictures: (gray, [(mm ahead, mm to his right, turned) of each block read by its symbol]), levelled. With none, there must be no block in it at all:
    check by eye, as over a third of the pictures he had read nothing in showed one. Needs scikit-learn, which he doesn't."""
    from sklearn.neural_network import MLPClassifier

    rng = np.random.default_rng(seed)
    yes, no = [], []

    def window(light, seen, ahead, across, lower, cut):
        part, there, per_mm, middle = strip(light, seen, matrix, ahead, lower)
        left = int(round(across * per_mm + middle - SIDE / 2))
        if not 0 <= left <= part.shape[1] - SIDE:
            return None
        part, there = part[:, left:left + SIDE], there[:, left:left + SIDE].copy()
        if cut > 0:
            there[:, :cut] = 0
        elif cut < 0:
            there[:, cut:] = 0
        return (part, there) if there.mean() > 0.38 else None

    def rows_of(windows) -> np.ndarray:
        return even(np.stack([w for w, _ in windows]), np.stack([s for _, s in windows]))

    middles = []
    for gray, blocks in pictures:
        light, seen = ready(gray)
        here = [(a + BLOCK_MM / 2 * math.cos(t) - BLOCK_MM / 2, c - BLOCK_MM / 2 * math.sin(t)) for a, c, t in blocks]
        middles.append(here)
        got = []
        for ahead, across in here:
            if not 57 < ahead < 310:
                continue
            tilt = 1.2 + 0.012 * ahead  # his head can be most of a degree off
            for _ in range(6):
                cut = int(rng.integers(4, 13)) * int(rng.choice((-1, 1))) if rng.random() < 0.5 else 0
                got.append(window(light, seen, ahead * rng.uniform(0.95, 1.06), across + rng.normal(0, 3), rng.normal(0, tilt), cut))
            for _ in range(5):  # beside it, or the wrong size for where it stands
                off = rng.uniform(32, 60) * rng.choice((-1, 1)) if rng.random() < 0.6 else rng.normal(0, 8)
                size = 1.0 if abs(off) > 30 else rng.choice((rng.uniform(0.5, 0.72), rng.uniform(1.4, 1.9)))
                w = window(light, seen, min(306, max(58, ahead * size)), across + off, rng.normal(0, tilt), 0)
                if w and all(abs(across + off - c) > 30 or not 0.75 < ahead * size / a < 1.35 for a, c in here):
                    no.append(w)
        yes += [w for w in got if w]
        for _ in range(3):
            ahead, across = rng.choice(AHEAD), 0.0
            across = rng.uniform(-0.5, 0.5) * ahead
            w = window(light, seen, ahead, across, rng.normal(0, 4), 0)
            if w and all(abs(across - c) > 45 for _, c in here):
                no.append(w)
    good, bad = rows_of(yes), rows_of(no)
    good = np.concatenate([good, good.reshape(-1, SIDE, SIDE)[:, :, ::-1].reshape(len(good), -1)])
    bad = np.concatenate([bad, bad.reshape(-1, SIDE, SIDE)[:, :, ::-1].reshape(len(bad), -1)])
    model = None
    for go in range(rounds):
        net = MLPClassifier((48, 16), alpha=3e-3, batch_size=256, learning_rate_init=1.5e-3, max_iter=9, tol=0.0, random_state=seed + go)
        x, y = np.concatenate([good, bad]), np.r_[np.ones(len(good)), np.zeros(len(bad))]
        net.fit(x, y)
        model = [(w.astype(np.float32), b.astype(np.float32)) for w, b in zip(net.coefs_, net.intercepts_)]
        say(f"round {go + 1}: {len(good)} windows with a block, {len(bad)} without")
        if go == rounds - 1:
            break
        for which in rng.permutation(len(pictures))[:600]:  # what still fools it. Only where he had read a symbol, or an unread block could be among them
            here = middles[which]
            rows, places = every_window(pictures[which][0], matrix, float(rng.normal(0, 2)), 2)
            score = likely(rows, model)
            wrong = [i for i in np.argsort(-score)[:60] if score[i] > 0.4 and all(abs(places[i][1] - c) > 45 for _, c in here)][:8]
            if wrong:
                bad = np.concatenate([bad, rows[wrong]])
    return model


def save(model) -> None:
    np.savez_compressed(MODEL, **{f"{name}{i}": part for i, pair in enumerate(model) for name, part in zip("wb", pair)})
