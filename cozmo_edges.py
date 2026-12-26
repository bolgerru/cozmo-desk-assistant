"""Finds the right-hand edge of the desk with his edge sensor (the owner asked: "there's actually more space to the right than he thinks").

Part of cozmo_alive.py, not a script, and a move for the command line only: --do '[{"do":"feel_right"},{"do":"home"}]'. He reads the logo, drives out to a few
places, faces the edge and creeps over his fence until the sensor sees the drop, then backs off the way he came. It changes no numbers itself: it prints what
he found and keeps it in camera_log/edges.jsonl. RIGHT_EDGE in cozmo_desk.py is then set by hand.

First go, on him: 126 to 196 mm. Only a reading straight off the charger, or right after reading the logo from under CLEAR_VIEW, was to be trusted, and
those three said 134, 126 and 132. The rest were high because he was really 2 to 5 cm further to the owner's left than he thought: feel_drift found out why, and
SLIDE in cozmo_desk.py now counts it. If the readings creep up again, that has changed; don't widen the fence.
"""

import json
import math
import statistics
import time

import cozmo_desk
from cozmo_desk import CHECK_EVERY, REAR, SENSOR_AHEAD, body_gap
from cozmo_explore import SPEED, StopRun
from cozmo_marker import HEAD_ANGLE, Eyes

ROWS = 90, 155, 220, 285  # mm out from his start spot, where he feels for it
START = 40  # mm to the right he starts from: he can still turn there
BEYOND = 130  # mm past the edge on his map that he may look. More than that and it's the sensor, or his place, that's wrong
RUN_ON = 4.0  # mm he rolls between the sensor seeing the drop and standing still, at SPEED
STRAIGHT = math.radians(6)
LANE = 42  # mm from him to the middle of a block, all along the way he creeps: he mustn't push one off
DRIFT_ROW = 150  # mm out from his start spot, for the drift test: room to turn, and clear of the block on the corner
DRIFTED = 40  # mm the edge may seem to have moved before the drift test ends. The first time he went on to 114 mm, then drove blind into the corner by the monitor and got stuck
CORNER_LOOK = 190  # mm from a block, to see where it stands


class Drifted(Exception):
    """His map is too far out to go on without the logo."""


class Edges:
    """Mixed into Character in cozmo_alive.py."""

    def do_feel_right(self) -> bool:
        """Twice at each place. Going out he only counts from his charger, where he knows best where he is. Coming back he reads the logo first each time, as
        that's what the fence goes by the rest of the day."""
        found = {"counted": self.feel_rows(ROWS, False), "by the logo": self.feel_rows(ROWS[::-1], True)}
        for how, edges in found.items():
            if edges:
                rights = [right for _, right in edges]
                self.desk.say(f"RIGHT EDGE, {how}: " + ", ".join(f"{right / 10:.1f} cm at {out / 10:.0f} cm out" for out, right in edges)
                              + f". Middle one {statistics.median(rights) / 10:.1f}. On his map it is {cozmo_desk.RIGHT_EDGE / 10:.1f}.")
        if not any(found.values()):
            self.desk.say("He didn't find the right-hand edge anywhere.")
        return any(found.values())

    def feel_rows(self, rows, logo: bool) -> list:
        desk, found = self.desk, []
        for row in rows:
            if self.block_on_lane(row):
                continue
            if logo:
                desk.unseen = CHECK_EVERY
                self.sure_of_place()
                if desk.unseen or desk.lost:
                    desk.say("  he couldn't check his place by the logo, so this one would be a guess")
                    continue
            desk.go_to(row, START)
            if math.dist(desk.where()[:2], (row, START)) > 30:
                desk.say(f"  he couldn't get to {(row + REAR) / 10:.0f} cm out")
                continue
            desk.face(math.pi / 2)
            self.look()  # one he hadn't seen before: he mustn't push it off
            if self.block_on_lane(row):
                continue
            edge = self.creep("logo" if logo else "counted")
            if edge is not None:
                found.append(edge)
        return found

    def do_feel_drift(self) -> bool:
        """What makes him end up further left than he thinks? The edge never moves, so he touches it again and again with one kind of move in between, and looks
        at the block on the corner. His map isn't put right meanwhile, so whatever the edge and the block seem to do is his own drift. Kept in drift_test.jsonl."""
        desk, rows = self.desk, []

        def note(what: str, **more) -> None:
            x, y, heading = desk.where()
            since = {k: round(v, 3) for k, v in desk.since.items()}
            rows.append(dict(at=time.time(), after=what, x=round(x, 1), y=round(y, 1), heading=round(math.degrees(heading), 2), since=since, **more))
            with open(cozmo_desk.PICTURES / "drift_test.jsonl", "a", encoding="utf-8") as log:
                log.write(json.dumps(rows[-1]) + "\n")

        def touch(what: str) -> None:
            if self.block_on_lane(desk.where()[0]):
                raise StopRun("a block is in the way of the edge test")
            desk.face(math.pi / 2)
            edge = self.creep("drift")
            note(what, edge=edge and round(edge[1], 1))
            felt = [r["edge"] for r in rows if r.get("edge")]
            if felt and abs(felt[-1] - felt[0]) > DRIFTED:
                raise Drifted

        def block(what: str) -> None:
            desk.face(0.0)
            for b in self.look_now(5)[0]:
                mx, my = b.middle()
                note(what, block=b.number, bx=round(mx, 1), by=round(my, 1), way=round(math.degrees(math.remainder(b.way, math.tau)), 1))

        def logo(what: str) -> None:
            desk.aim_head(HEAD_ANGLE)
            desk.still(0.4)
            desk.eyes = desk.eyes or Eyes(self.cli)
            seen = desk.eyes.look(8, 4.0, wait=0.0)
            note(what, logo=seen and [round(float(v), 2) for v in seen[:3]])

        def there_and_back(far: float) -> None:
            for way in ("forward", "back"):
                why, _ = desk.driver.travel(way, far, lambda: bool(desk.where()))
                time.sleep(0.3)
                if why != "done":
                    raise StopRun(f"the drift test was cut short ({why})")

        try:
            self.drift_steps(touch, block, logo, there_and_back)
        except Drifted:
            desk.say(f"  his map is over {DRIFTED} mm out by now, so the drift test ends here and he finds the logo")
        desk.unseen = CHECK_EVERY
        desk.say("DRIFT TEST done: " + ", ".join(f"{r['edge']}" for r in rows if "edge" in r))
        return True

    def drift_steps(self, touch, block, logo, there_and_back) -> None:
        desk, x0 = self.desk, DRIFT_ROW
        desk.go_to(x0, START)
        desk.face(math.pi / 2)
        self.look()
        touch("start")
        for _ in range(2):
            touch("nothing")
        block("start")
        touch("quarter turn and back")
        for _ in range(2):
            desk.face(0.0)
            touch("quarter turn and back")
        for _ in range(2):
            desk.face(0.0)
            there_and_back(80)
            touch("80 mm out and back")
        block("half way")
        touch("quarter turn and back")
        for sign in (1, -1):
            for part in range(1, 5):
                desk.driver.turn(sign * math.pi / 2 / desk.turn_scale, lambda: bool(desk.where()))
                time.sleep(0.2)
                desk.where()
            touch("full circle " + ("left" if sign > 0 else "right"))
        for _ in range(2):
            desk.go_to(*desk.hub)
            desk.go_to(x0, START)
            touch("to the middle and back")
        # and is what the logo tells him right? Straight back from the edge he knows how far right he is, to a few mm
        desk.driver.travel("back", START, lambda: bool(desk.where()), speed=SPEED)
        time.sleep(0.3)
        desk.face(math.pi)
        logo("logo, far")
        gap = desk.where()[0] - 60
        desk.driver.travel("forward", gap, lambda: bool(desk.where()), speed=SPEED)
        time.sleep(0.3)
        logo("logo, near")
        desk.driver.travel("back", gap, lambda: bool(desk.where()), speed=SPEED)
        time.sleep(0.3)
        touch("the logo looks")
        block("end")

    def do_see_corners(self) -> bool:
        """A close look at each block he knows of, just after reading the logo: they stand on the corners of the desk, and show where those are."""
        desk = self.desk
        self.take_stock()
        for number, (block, _) in sorted(self.known.items()):
            bx, by = block.middle()
            desk.unseen = CHECK_EVERY
            self.sure_of_place()
            away = math.atan2(-by, 120 - bx)  # from the block towards the middle of the desk
            if by < -120:  # round the corner of the monitor
                self.go_near(295, -30)
            self.go_near(bx + CORNER_LOOK * math.cos(away), by + CORNER_LOOK * math.sin(away))
            x, y, _ = desk.where()
            desk.face_way(math.atan2(by - y, bx - x))
            seen = [b for b in self.look() if b.number == number]
            x, y, heading = desk.where()
            if not seen:
                desk.say(f"  he couldn't see block {number} from {(x + REAR) / 10:.0f} cm out, {y / 10:.0f} right")
                continue
            mx, my = seen[0].middle()
            desk.say(f"BLOCK {number}: middle {(mx + REAR) / 10:.1f} cm out, {my / 10:.1f} right, turned {math.degrees(seen[0].way):.0f}, seen from {math.dist((x, y), (mx, my)) / 10:.0f} cm")
        return True

    def block_on_lane(self, row: float) -> bool:
        lane = [(row, y) for y in range(START, int(cozmo_desk.RIGHT_EDGE) + BEYOND, 10)]
        blocks = [b.middle() for n, (b, _) in list(self.known.items()) if n != self.holding] + ([self.maybe_loose] if self.maybe_loose else [])
        if any(body_gap(x, y, math.pi / 2, b) < LANE for x, y in lane for b in blocks):
            self.desk.say(f"  a block is in the way {(row + REAR) / 10:.0f} cm out, so he leaves that place out")
            return True
        return False

    def creep(self, how: str) -> tuple[float, float] | None:
        """Over the fence, slowly, to the drop and back. Gives where it is, in mm out and right, or None."""
        desk = self.desk
        x, y, heading = desk.where()
        if abs(heading - math.pi / 2) > STRAIGHT:
            desk.say("  not facing the edge squarely enough")
            return None
        if desk.driver.ignore_edge or not desk.driver.cliff_raw or desk.driver.edge:  # nothing else stops him out there
            raise StopRun("his edge sensor isn't working, so he won't go near the edge")
        most = cozmo_desk.RIGHT_EDGE + BEYOND - y - SENSOR_AHEAD
        busy, desk.busy = desk.busy, True  # no stopping to chat on the brink
        try:
            why, gone = desk.driver.travel("forward", most, lambda: bool(desk.where()), speed=SPEED)
            time.sleep(0.4)
            ex, ey, facing = desk.where()
            raw = desk.driver.cliff_raw
            desk.driver.check()
            out = ex + REAR + SENSOR_AHEAD * math.cos(facing)
            right = ey + SENSOR_AHEAD * math.sin(facing) - (RUN_ON if why == "edge" else 0)
            back, _ = desk.driver.travel("back", max(0.0, math.dist((x, y), (ex, ey))), lambda: bool(desk.where()), speed=SPEED)
            time.sleep(0.3)
            desk.where()
        finally:
            desk.busy = busy
        desk.unseen += 1
        with open(cozmo_desk.PICTURES / "edges.jsonl", "a", encoding="utf-8") as log:
            log.write(json.dumps(dict(at=time.time(), side="right", how=how, why=why, out=round(out), right=round(right, 1), facing=round(math.degrees(facing), 1),
                                      gone=round(gone), sensor=raw, map=cozmo_desk.RIGHT_EDGE)) + "\n")
        desk.say(f"  {why}: {right / 10:.1f} cm right at {out / 10:.0f} cm out (sensor {raw}), then back: {back}")
        if desk.driver.edge:
            raise StopRun("he is still at the edge after backing up")
        return (out, right) if why == "edge" else None
