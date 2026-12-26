"""The pyramid (the owner said yes): two blocks side by side and the third across both. Part of cozmo_alive.py, not a script.

He can't stack three high: he tips with two on his lift, and one held up is too low for a third storey. Two side by side are as high as one, and
the third may be a centimetre out either way. Every drive goes through the same fence checks as stacking.
"""

import itertools
import math
import time

import cv2
import numpy as np

import block_finder
import cozmo_desk
from block_play import LET_GO, ON_TOP, PRESS, TOP_VIEW, TOUCHING, Approach, Block, BlockPlay
from cozmo_desk import BLOCK_ROOM, NOSE, OPEN_WALLS, back_room, fits, in_fence, path_distance, way_in
from cozmo_explore import SPEED
from cozmo_marker import PICTURES, camera_matrix

HALF = block_finder.BLOCK_MM / 2
SPACING = block_finder.BLOCK_MM + 7.0  # mm from the middle of one to the middle of the other. The gap lets the second come down beside the first without catching it
REACH = NOSE + HALF  # from his middle to that of a block he touches
LOOK_FROM = 105.0  # mm short of touching: from here one 5 cm to the side is still in the picture
LAST_FROM = 55.0  # and from here both are, when he aims between them


def aside(spot: tuple, way: float, far: float) -> tuple[float, float]:
    """A place this many mm to his left of another, when he faces this way."""
    return spot[0] - far * math.sin(way), spot[1] + far * math.cos(way)


def short_of(spot: tuple, way: float, far: float) -> tuple[float, float]:
    return spot[0] - far * math.cos(way), spot[1] - far * math.sin(way)


class PyramidPlay(BlockPlay):
    ruled_out = ""  # why pair_cost() last said no
    pyramid = None  # (one, other, top) once he has built it. Only true while stacked is (top, one)

    def in_pyramid(self) -> bool:
        return bool(self.pyramid and self.stacked == (self.pyramid[2], self.pyramid[0]))

    def do_pyramid(self, again: int = 2, not_first: int | None = None) -> bool:
        desk = self.desk
        if len(self.numbers) < 3:
            self.tell("I need all three blocks for a pyramid.", "Confusion")
            return False
        if self.in_pyramid():
            self.tell("There's one standing already.")
            return True
        if not self.stacked and not self.holding:
            self.look()
            if not self.stacked and len(self.known) < 3:
                self.take_stock()
        if self.holding or self.stacked:
            first = self.holding or self.stacked[0]
            if not self.do_pick_up(first):
                return False
        else:  # the one he can get at now. The one behind it can wait until that has gone (pretend desk, 6 of 6 went for the one behind)
            can = {n for n, (b, _) in self.known.items() if self.reachable(b)}
            for first in sorted(self.numbers, key=lambda n: (n == not_first, n not in can, n not in self.known, 300 * self.behind(n) + self.awkward(n))):
                desk.say(f"  pyramid: block {first} first, with {self.behind(first)} in front of it. He can get at {sorted(can) or 'none'} as they stand")
                if self.do_pick_up(first):
                    break
            else:
                return False
        self.sure_of_place()
        plan = self.place_for_two(first)
        if plan is None:
            desk.say("  pyramid: nowhere for two side by side with the third still in reach")
            self.put_aside()
            if again and not self.holding:  # out here it's one less in the way of the others
                return self.do_pyramid(again - 1, first)
            self.tell("There isn't room for a pyramid with the blocks where they are.", "Confusion")
            return False
        spot, way, second, top = plan
        desk.say(f"  pyramid: block {first} at {spot[0]:.0f}, {spot[1]:.0f}, facing {math.degrees(way):.0f}, then {second} beside it and {top} across")
        if not self.stand(spot, way, 0.0) or not self.block_safe():
            self.put_aside()
            self.tell("I couldn't get to where I wanted to build it.", "Sadness")
            return False
        self.lower_here()
        for go in range(2):
            if not self.do_pick_up(second):
                return False
            if self.set_beside(first, [self.known[top][0]] if top in self.known else []):
                break
            if self.holding:
                self.put_aside()
            if go:
                self.tell("I couldn't get the two of them side by side.", "Sadness")
                return False
        if not self.do_pick_up(top):
            return False
        return self.set_across(first, second)

    def behind(self, number: int) -> int:
        """How many other blocks stand between this one and the middle of his area. He spent 7 minutes going round to the furthest of three in a row,
        past one right in front of him (p2)."""
        if number not in self.known:
            return 0
        x, y = self.known[number][0].middle()
        hx, hy = self.desk.hub
        far = math.dist((hx, hy), (x, y))
        return sum(math.dist((hx, hy), b.middle()) < far - 15 and path_distance(hx, hy, x, y, *b.middle()) < 62
                   for n, (b, _) in self.known.items() if n != number)

    def place_for_two(self, first: int):
        """Where the first block goes: its middle, how he'll face, and which block goes beside it and which on top."""
        rest = [n for n in self.numbers if n != first]
        for turns in ((0.0,), (0.0, 0.3, -0.3, 0.6, -0.6)):  # do_pick_up() can turn a block to face him, if he can't get at it as it stands
            best, least = None, math.inf
            for second, top in itertools.permutations(rest, 2):
                for mx, my in itertools.product(range(180, 346, 15), range(-60, 106, 15)):
                    for way in (0.0, math.pi / 2, -math.pi / 2, math.pi):
                        for side in (1, -1):
                            spot = aside((mx, my), way, side * SPACING / 2)
                            cost = self.pair_cost((mx, my), way, [self.known[n][0] for n in (second, top) if n in self.known], [spot], turns)
                            if cost is not None and cost + (0 if second < top else 1) < least:
                                best, least = (spot, way, second, top), cost + (0 if second < top else 1)
            if best:
                return best
        return None

    def no_good(self, why: str) -> None:
        self.ruled_out = why

    def pair_cost(self, mid: tuple, way: float, fetch: list, placed: list = (), turns: tuple = (0.0,)) -> float | None:
        """How handy a place is for two side by side, or None if it won't do. fetch: blocks he must still get at with the pair standing there."""
        desk = self.desk
        both = [aside(mid, way, SPACING / 2), aside(mid, way, -SPACING / 2)]
        if abs(mid[1]) < 85 and mid[0] < 230:
            return self.no_good("in front of the charger")
        for p in both:
            if not self.stays_on(Block(*short_of(p, way, HALF), way, 0), 5, way) or not all(
                    in_fence(p[0] + dx, p[1] + dy, OPEN_WALLS) for dx in (-26, 26) for dy in (-26, 26)):
                return self.no_good("too near an edge")
            if fetch and math.dist(p, fetch[-1].middle()) < 85:  # the one that goes on top. Any other has gone from where it was by then
                return self.no_good("too near the third block")
        was = cozmo_desk.body["holding"]
        try:
            cozmo_desk.body["holding"] = True
            for p in (mid, *both):
                far, near = short_of(p, way, REACH + LOOK_FROM), short_of(p, way, REACH)
                if not fits(*far, way, 0.0, OPEN_WALLS) or not fits(*near, way, BLOCK_ROOM, OPEN_WALLS) or back_room(*far, way) < 0:
                    return self.no_good("no room for him to stand")
            stand = short_of(mid, way, REACH + LOOK_FROM)
            if not desk.open_way(*desk.hub, way, *stand, [b.middle() for b in fetch[-1:]]):
                return self.no_good("no way to where he'd stand")
            cozmo_desk.body["holding"] = False
            for b in fetch:
                last = b is fetch[-1]  # by then the two stand side by side
                others = both if last else [*placed, fetch[-1].middle()]
                bx, by = b.middle()
                for room, turn in itertools.product((0.0, BLOCK_ROOM), turns):
                    a = b.way + turn
                    r = way_in(*desk.hub, 0.0, short_of((bx, by), a, HALF), a, others, (0, 1, -1, 2), room, TOUCHING, lambda a, b=b: self.stays_on(b, PRESS + 5, a))
                    if r and all(math.dist(p[:2], o) > (88 if last else 75) for p in r for o in others):  # he turned into one of the two (pretend desk)
                        break
                else:
                    return self.no_good(f"block {b.number} out of reach")
        finally:
            cozmo_desk.body["holding"] = was
        x, y, _ = desk.where()
        return math.dist((x, y), stand) / 10 + math.dist(desk.hub, stand) / 10 + 8 * abs(math.remainder(way, math.tau))

    def off_line(self, spot: tuple, way: float) -> tuple[float, float, float]:
        """mm to his left of the line that runs through this place, mm short of touching a block there, and degrees he's turned from it."""
        x, y, heading = self.desk.where()
        c, s = math.cos(way), math.sin(way)
        return ((y - spot[1]) * c - (x - spot[0]) * s, (spot[0] - x) * c + (spot[1] - y) * s - REACH, math.degrees(math.remainder(heading - way, math.tau)))

    def stand(self, spot: tuple, way: float, short: float) -> bool:
        """Face this way with a block against his lift this many mm short of the place."""
        desk = self.desk
        goal = short_of(spot, way, REACH + short)
        for go in range(3):
            off, left, twist = self.off_line(spot, way)
            if abs(off) < 11 and abs(left - short) < 18 and abs(twist) < 4:
                return True
            if math.hypot(off, left - short) > 45:
                desk.go_to(*goal, way)
            elif abs(off) >= 11 or abs(left - short) >= 18:
                self.step_to(*goal, None, way)
            if not desk.face_way(way, BLOCK_ROOM):
                return False
        off, left, twist = self.off_line(spot, way)
        return abs(off) < 14 and abs(left - short) < 25 and abs(twist) < 5

    def along(self, spot: tuple, way: float, short: float) -> str:
        """Straight along that line until a block against his lift is this many mm short of the place."""
        desk = self.desk
        hold = Approach(self, Block(*short_of(spot, way, HALF), way, 0), look=False)
        left = self.off_line(spot, way)[1] - short
        if left < 3:
            return "done"
        return desk.driver.travel("forward", left, lambda: desk.ok(BLOCK_ROOM - 4), steer=hold.steer, speed=SPEED)[0]

    def back_off(self, far: float) -> None:
        self.desk.driver.travel("back", far, lambda: self.desk.ok(BLOCK_ROOM - 4), speed=SPEED)
        time.sleep(0.3)

    def beside_spot(self, base: Block, fetch: list):
        """Where the block he holds goes, so that it stands right beside this one: its middle and how he'll face."""
        best, least, ruled = None, math.inf, []
        for quarter in range(4):
            way = math.remainder(base.way + quarter * math.pi / 2, math.tau)
            for side in (1, -1):
                cost = self.pair_cost(aside(base.middle(), way, side * SPACING / 2), way, fetch)
                if cost is None:
                    ruled.append(f"{math.degrees(way):.0f}{'+' if side > 0 else '-'} {self.ruled_out}")
                elif cost < least:
                    best, least = (way, side), cost
        if best is None:
            x, y = base.middle()
            self.desk.say(f"  pyramid: no room beside block {base.number} at {x:.0f}, {y:.0f}: " + ", ".join(ruled))
        return best

    def set_beside(self, base: int, fetch: list) -> bool:
        """Put the block he holds down right beside another, its front level with that one's."""
        desk, held = self.desk, self.holding
        was_busy, was_handling = desk.busy, self.handling
        for go in range(3):
            if desk.slipped:  # lifting this one pushed him about, and stays_on() then keeps 65 mm more from the edges
                self.sure_of_place()
            found = self.find((held, *self.others(base)))
            if found is None or not self.still_holding():
                return False
            plan = self.beside_spot(found, fetch)
            if plan is None:
                return False
            way, side = plan
            if not self.stand(aside(found.middle(), way, side * SPACING), way, LOOK_FROM):
                desk.say("  pyramid: couldn't get in line beside it")
                self.to_hub()
                continue
            desk.busy = self.handling = True
            try:
                seen = next((b for b in self.look_now(8)[0] if b.number == base and abs(math.remainder(b.way - way, math.tau)) < 0.35), None)
                if seen is None:
                    desk.say(f"  pyramid: can't see block {base} from here")
                else:
                    self.note(seen)
                    spot, way = aside(seen.middle(), seen.way, side * SPACING), seen.way
                    why = self.along(spot, way, 2.0)
                    off, left, twist = self.off_line(spot, way)
                    desk.say(f"  pyramid: beside block {base}: {off:+.0f} mm to his left, {left:.0f} mm short, {twist:+.0f} degrees ({why})")
                    if why == "done" and abs(off) < 3.5 and abs(twist) < 5:
                        self.snap("beside")
                        self.lower_here(LOOK_FROM + 10)
                        return self.are_beside(base, held)
                self.back_off(60)
            finally:
                desk.busy, self.handling = was_busy, was_handling
        return False

    def are_beside(self, one: int, other: int) -> bool:
        """Whether these two stand side by side, near enough for a third across them."""
        if one not in self.known or other not in self.known:
            self.desk.say(f"  pyramid: he can't see both, only {sorted(self.known)}")
            return False
        a, b = self.known[one][0], self.known[other][0]
        ax, ay, bx, by = *a.middle(), *b.middle()
        across = abs((by - ay) * math.cos(a.way) - (bx - ax) * math.sin(a.way))
        deep = (bx - ax) * math.cos(a.way) + (by - ay) * math.sin(a.way)
        twist = math.degrees(math.remainder(b.way - a.way, math.pi / 2))
        good = 40 < across < 64 and abs(deep) < 13 and abs(twist) < 14
        self.desk.say(f"  pyramid: they stand {across:.0f} mm apart, one {deep:+.0f} mm deeper, {twist:+.0f} degrees: {'side by side' if good else 'not good enough'}")
        return good

    def between(self, one: int, other: int, way: float | None = None):
        """The middle of the two and how to face them square on, from what he knows now."""
        a, b = self.known[one][0].middle(), self.known[other][0].middle()
        line = math.atan2(b[1] - a[1], b[0] - a[0]) + math.pi / 2
        # Each of the three is a few degrees out: the line between them, and how each looks turned
        off = [math.remainder(self.known[n][0].way - line, math.pi / 2) for n in (one, other)]
        if max(map(abs, off)) < 0.35:
            line += sum(off) / 3
        ways = [math.remainder(line, math.tau), math.remainder(line + math.pi, math.tau)]
        mid = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        if way is None:
            costs = [(c, w) for w in ways if (c := self.pair_cost(mid, w, [])) is not None]
            return (mid, min(costs)[1]) if costs else None
        return mid, min(ways, key=lambda w: abs(math.remainder(w - way, math.tau)))

    def set_across(self, one: int, other: int) -> bool:
        """Put the block he holds on top of the two, half on each."""
        desk, top = self.desk, self.holding
        was_busy, was_handling = desk.busy, self.handling
        for go in range(4):
            if desk.slipped:
                self.sure_of_place()
            for n in (one, other):
                if n not in self.known and self.find((top, *self.others(n))) is None:
                    return False
            if not self.still_holding():
                return False
            plan = self.between(one, other)
            if plan is None or not self.stand(*plan, LOOK_FROM):
                desk.say("  pyramid: couldn't get in line with the two")
                self.to_hub()
                self.sure_of_place()
                continue
            desk.busy = self.handling = True
            try:
                way, good = plan[1], True
                for short in (LOOK_FROM, LAST_FROM):
                    seen = {b.number: b for b in self.look_now(8)[0] if b.number in (one, other)}
                    if len(seen) == 1 and short == LAST_FROM:  # one is just out of the picture: it hasn't moved against the other
                        n, b = next(iter(seen.items()))
                        old, gone = self.known[n][0].middle(), other if n == one else one
                        far = self.known[gone][0]
                        seen[gone] = far._replace(x=far.x + b.middle()[0] - old[0], y=far.y + b.middle()[1] - old[1])
                        desk.say(f"  pyramid: he sees only block {n} from here, so he's going by that")
                    if len(seen) < 2:
                        desk.say(f"  pyramid: he sees {sorted(seen)} from here, not both")
                        good = False
                        break
                    self.note(seen[one])
                    self.note(seen[other])
                    spot, way = self.between(one, other, way)
                    off, left, twist = self.off_line(spot, way)
                    desk.say(f"  pyramid: {off:+.0f} mm to the left of between them, {left:.0f} mm from touching, {twist:+.0f} degrees")
                    if short == LAST_FROM and (abs(off) > 9 or abs(twist) > 9):
                        good = False
                        break
                    if self.along(spot, way, LAST_FROM if short == LOOK_FROM else 8.0) != "done":
                        good = False
                        break
                    time.sleep(0.3)
                if good:
                    hold = Approach(self, Block(*short_of(spot, way, HALF), way, 0), look=False)
                    why, _ = self.drive_in(max(4.0, self.off_line(spot, way)[1]), lambda: desk.ok(BLOCK_ROOM - 4), hold.steer)
                    off, left, twist = self.off_line(spot, way)
                    desk.say(f"  pyramid: letting go {off:+.0f} mm to the left of between them, {twist:+.0f} degrees ({why})")
                    if why in ("done", "bump") and abs(off) < 8:
                        return self.let_go_across(one, other, top)
                self.back_off(80)
            finally:
                desk.busy, self.handling = was_busy, was_handling
        self.put_aside()
        self.tell("I couldn't line up with the two of them.", "Sadness")
        return False

    def let_go_across(self, one: int, other: int, top: int) -> bool:
        desk = self.desk
        self.snap("across")
        self.cli.set_lift_height(ON_TOP, max_speed=1.0)
        time.sleep(1.5)
        self.cli.set_lift_height(LET_GO, max_speed=1.0)
        time.sleep(0.8)
        self.holding = self.held_view = None
        cozmo_desk.body["holding"] = False
        self.back_off(TOP_VIEW - REACH + HALF + 15)
        desk.unseen += 1
        self.settle()
        on = self.capped(one, other, top)
        desk.say(f"  pyramid: block {top} on both: {on or 'cannot tell'}")
        worked = sum(on) * 2 >= max(1, len(on)) and bool(on)
        if worked or not any(b.number == top for b in self.look()):  # not on the desk either: leave it alone, as it may well be up there
            self.stacked, self.pyramid = (top, one), (one, other, top)
            self.note(self.known[one][0]._replace(number=top) if one in self.known else Block(*desk.where(), top))
            self.share()
        if worked:
            self.noise("happy")
            self.tell("That's a pyramid.", "Excitement")
            self.proud()
        elif self.in_pyramid():
            self.tell("I can't see whether that worked.", "Confusion")
        else:
            self.tell("It fell off.", "Annoyance")
        self.settle()
        return worked

    def capped(self, one: int, other: int, top: int) -> list[bool]:
        """For each picture that shows both: is the third where its symbol would be, one block up and midway?"""
        found = []
        self.desk.aim_head(0.0)
        self.desk.still(0.2)
        for gray in self.pictures(8, 4.0):
            up, matrix = self.head_up(), camera_matrix(self.cli, gray.shape[1])
            level = block_finder.levelled(gray, matrix, up) if abs(up) > 0.01 else gray
            seen = {b["number"]: b for b in self.blocks_in(gray, up)}
            cv2.imwrite(str(PICTURES / "pyramid.png"), gray)
            if one in seen and other in seen:
                middle = dict(seen[one], quad=((seen[one]["quad"] + seen[other]["quad"]) / 2).astype(np.float32), ahead=(seen[one]["ahead"] + seen[other]["ahead"]) / 2)
                found.append(top in (block_finder.on_top(level, matrix, middle, self.symbols), block_finder.on_top_raw(gray, matrix, middle, up, self.symbols)))
        return found
