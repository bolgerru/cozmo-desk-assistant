"""Cozmo wanders slowly, turning away from edges and bumps. FLOOR ONLY for now.

Run:  .venv\\Scripts\\python.exe cozmo_explore.py --floor [--seconds 30]     (Ctrl+C stops him)

His one edge sensor faces down at the front, so he only drives forward into new ground. He reverses only
over ground he has just covered. Turning swings his back end round blind.
"""

import argparse
import math
import random
import sys
import threading
import time
from collections import deque

import pycozmo
from pycozmo.protocol_encoder import EnableStopOnCliff
from pycozmo.robot import RobotStatusFlag as Flag

from cozmo_say import robot, talking_lock
from cozmo_test import on_cozmo_network

SPEED = 30.0  # mm/s, about a seventh of his top speed
TURN_SPEED = math.radians(45)
MAX_LEG_MM = 150
EDGE_TEST_MM = 200
BACK_UP_MM = 50
EDGE_BELOW = 600  # the desk reads about 875, a drop about 1
MAX_TILT = math.radians(12)
STALE_S = 0.4  # no news from him for this long means stop
GAP_S = 10  # and this long means he's gone. In between he stands still and then carries on
MIN_BATTERY = 3.6
LOW_FOR_S = 2.0  # the voltage dips for a moment when his motors work hard, so only a lasting low counts
MAX_SECONDS = 120


class StopRun(Exception):
    """Something needs a person, so the run ends."""


class Called(Exception):
    """Someone said the wake phrase, so he has stopped to listen. He can carry on afterwards."""


class Driver:
    def __init__(self, cli):
        self.cli = cli
        self.lock = threading.Lock()
        self.coast = 0.08  # seconds he runs on for after being told to stop turning. run_on() keeps it right
        self.drive_scale = 1.0  # how far he really goes for each mm he counts
        self.most_bend = 8.0  # mm/s between a wheel and his speed when steering. 18 while lining up on a block
        self.cruise, self.turn_cruise = SPEED, TURN_SPEED  # cozmo_desk.py goes faster, slowing near the end
        self.back_room = lambda: math.inf  # mm he may still reverse: cozmo_desk.py sets it. Nothing on him can see a drop behind
        self.stopped_at = 0.0  # when his wheels last stopped
        self.gentle = lambda: False  # True while he carries a block: then no faster than, when none fell off
        self.drop_ahead = lambda: math.inf  # mm from his nose to a drop, going by the map. cozmo_desk.py sets it, and he slows down for it
        self.called = lambda: False  # cozmo_alive.py puts its check for the wake phrase here
        self.moving = None  # None, "forward", "back" or "turn"
        self.edge = False
        self.ignore_edge = False  # only cozmo_desk.py sets this, for the ramp off the charger
        self.max_tilt = MAX_TILT
        self.may_rear = False  # only while he pulls on a block to roll it: pressing on it lifts his front, like being picked up (r110)
        self.steepest = 0.0  # degrees, since cozmo_desk.py last set it to 0
        self.stuck = ""
        self.turn_ended = ""  # why the last turn stopped: done, edge, fence or too slow
        self.fatal = None
        self.min_battery = MIN_BATTERY
        self.low_since = None
        self.last_state = time.monotonic()
        self.wheels = (0.0, 0.0)  # what his wheels were last told
        self.resumed, self.waited = 0.0, 0.0  # when the last gap in his reports ended, and how long gaps have taken in all
        self.rest_pitch = cli.pose_pitch.radians
        self.cliff_raw = None
        cli.add_handler(pycozmo.protocol_encoder.RobotState, self.on_state)

    def on_state(self, _, pkt) -> None:
        """Runs on every report from him, about 30 times a second."""
        with self.lock:
            self.last_state = time.monotonic()
            self.cliff_raw = pkt.cliff_data_raw[0]
            sees_edge = bool(pkt.status & Flag.CLIFF_DETECTED) or self.cliff_raw < EDGE_BELOW
            self.edge = sees_edge and not self.ignore_edge
            self.steepest = max(self.steepest, abs(math.degrees(pkt.pose_pitch_rad - self.rest_pitch)))
            if pkt.status & (Flag.IS_FALLING if self.may_rear else Flag.IS_PICKED_UP | Flag.IS_FALLING):
                self.fatal = "he was picked up"
            elif abs(pkt.pose_pitch_rad - self.rest_pitch) > self.max_tilt:
                tilt = math.degrees(pkt.pose_pitch_rad - self.rest_pitch)
                self.fatal = self.fatal or f"he is tilted {tilt:.0f} degrees"
            if 0 < pkt.battery_voltage < self.min_battery:
                self.low_since = self.low_since or self.last_state
                if self.last_state - self.low_since > LOW_FOR_S:
                    self.fatal = self.fatal or f"his battery is low ({pkt.battery_voltage:.2f} V)"
            else:
                self.low_since = None
            if self.moving and (self.fatal or (self.edge and self.moving != "back")):
                self.cli.stop_all_motors()
                self.moving = None

    def check(self) -> None:
        if self.fatal:
            raise StopRun(self.fatal)
        if time.monotonic() - self.last_state > STALE_S:
            self.wait_for_news()

    def wait_for_news(self) -> None:
        """His reports have stopped. Stop his wheels and give the Wi-Fi a moment, then carry on with what he was doing."""
        began = time.monotonic()
        while time.monotonic() - self.last_state > STALE_S:
            if time.monotonic() - began > GAP_S:
                raise StopRun("he stopped reporting")
            self.cli.stop_all_motors()
            time.sleep(0.1)
        self.waited += time.monotonic() - began
        print(f"  (no news from him for {time.monotonic() - began + STALE_S:.1f} s)", flush=True)
        time.sleep(0.2)
        if self.fatal:
            raise StopRun(self.fatal)
        with self.lock:
            if self.moving and not self.edge:
                self.cli.drive_wheels(*self.wheels)
        self.resumed = time.monotonic()

    def start(self, kind: str, left: float, right: float) -> bool:
        """Begin moving, unless something is already wrong."""
        end = time.monotonic() + 5  # a short Wi-Fi gap while he stands still is harmless, so wait it out
        while time.monotonic() - self.last_state > STALE_S / 2 and time.monotonic() < end:
            time.sleep(0.02)
        self.check()
        with self.lock:
            if self.fatal or (self.edge and kind != "back"):
                return False
            self.moving, self.wheels = kind, (left, right)
            self.cli.drive_wheels(left, right)
            return True

    def safe_speed(self) -> float:
        """How fast he may go forwards this near a drop. If his map is right his fence stops him well before it. If it isn't, his edge sensor
        has to, and he needs about 0.15 s to stop."""
        return max(SPEED, min((self.drop_ahead() - 15) * 1.5, 80.0 if self.gentle() else math.inf))

    def stop(self) -> None:
        with self.lock:
            self.moving, self.stopped_at = None, time.monotonic()
            self.cli.stop_all_motors()

    def travel(self, kind: str, distance: float, allowed=lambda: True, steer=None,
               speed: float | None = None) -> tuple[str, float]:
        """Drive straight while allowed() is true.

        steer(), if given, returns how fast to turn in radians a second, to hold a line.
        Returns why he stopped (done, edge, bump or fence) and how far he got in mm.
        """
        sign = -1 if kind == "back" else 1
        speed = min(speed or self.cruise, 80.0) if self.gentle() else speed or self.cruise
        patience = distance / speed * 1.5 + 2
        x, y = self.cli.pose.position.x, self.cli.pose.position.y
        heading = self.cli.pose.rotation.angle_z.radians
        slow_since = None
        gone = 0.0
        if self.called():
            raise Called
        if kind == "back" and self.back_room() <= 0:
            print("  won't reverse any nearer the edge", flush=True)
            return "fence", 0.0
        started, waited = time.monotonic(), self.waited
        try:
            if not self.start(kind, sign * speed, sign * speed):
                self.check()
                return "edge", 0.0
            while True:
                time.sleep(0.02)
                self.check()
                if self.called():
                    raise Called  # finally stops his wheels
                gone = math.hypot(self.cli.pose.position.x - x, self.cli.pose.position.y - y) * self.drive_scale
                now = time.monotonic()
                if self.edge and kind != "back":
                    return "edge", gone
                if kind == "back" and self.back_room() <= 0:
                    print("  won't reverse any nearer the edge", flush=True)
                    return "fence", gone
                if not allowed():
                    return "fence", gone
                if gone >= distance:
                    return "done", gone
                slower = min(speed, self.safe_speed()) if kind != "back" else speed
                if distance - gone < speed * 0.4 and not steer:
                    slower = min(slower, max(SPEED, (distance - gone) * 2.0))  # slow down for the last bit, so he doesn't roll past
                if speed > SPEED and (slower < speed * 0.88 or slower == SPEED):
                    speed = slower
                    if not self.start(kind, sign * speed, sign * speed):
                        self.check()
                        return "edge", gone
                turned = self.cli.pose.rotation.angle_z.radians - heading
                turned = math.atan2(math.sin(turned), math.cos(turned))
                actual = abs(self.cli.left_wheel_speed.mmps + self.cli.right_wheel_speed.mmps) / 2
                slow = now - max(started, self.resumed) > 0.6 and actual < speed * 0.4
                slow_since = (slow_since or now) if slow else None
                if steer:
                    bend = max(-self.most_bend, min(self.most_bend, steer() * 45.0 / 2))
                    if not self.start(kind, sign * speed - bend, sign * speed + bend):
                        self.check()
                        return "edge", gone
                if abs(turned) > math.radians(30 if steer else 10) or (slow_since and now - slow_since > 0.3):
                    return "bump", gone
                if now - started - (self.waited - waited) > patience:
                    return "bump", gone
        finally:
            self.stop()

    def curve(self, follower, where, allowed=lambda: True) -> tuple[str, float]:
        """Drive a curve from cozmo_curves.py, steering by where() he really is. Every stop travel() has holds here too.
        Returns why he stopped (done, edge, bump, fence or strayed) and how far he got in mm."""
        kind = "back" if follower.path.back else "forward"
        if self.called():
            raise Called
        started, waited, slow_since, gone = time.monotonic(), self.waited, None, 0.0
        patience = follower.path.seconds * 1.8 + 2
        x, y, heading = where()
        turned, faced, last, orders = 0.0, heading, started, deque([0.0] * 4, maxlen=4)
        try:
            while True:
                if kind == "back" and self.back_room() <= 0:
                    print("  won't reverse any nearer the edge", flush=True)
                    return "fence", gone
                if not allowed():
                    return "fence", gone
                follower.limit = math.inf if kind == "back" else self.safe_speed()
                wheels = follower.update(x, y, heading)
                if wheels is None:
                    return "done", gone
                if not self.start(kind, *wheels):
                    self.check()
                    return "edge", gone
                time.sleep(0.02)
                self.check()
                if self.called():
                    raise Called
                if self.edge and kind != "back":
                    return "edge", gone
                was = x, y
                x, y, heading = where()
                gone += math.dist(was, (x, y))
                now = time.monotonic()
                actual = abs(self.cli.left_wheel_speed.mmps + self.cli.right_wheel_speed.mmps) / 2
                slow = now - max(started, self.resumed) > 0.7 and actual < abs(sum(wheels)) / 2 * 0.4
                slow_since = (slow_since or now) if slow else None
                step, asked = math.remainder(heading - faced, math.tau), orders[0] * min(0.1, now - last)  # it takes his treads a moment to answer
                orders.append(follower.told)
                turned += step
                follower.ordered += asked
                follower.felt(asked, step)
                faced, last = heading, now
                if abs(follower.off) > 25:
                    return "strayed", gone
                if (slow_since and now - slow_since > 0.3) or now - started - (self.waited - waited) > patience:
                    return "bump", gone
        finally:
            self.stop()
            follower.turned = turned

    def turn(self, angle: float, allowed=lambda: True) -> bool:
        """Turn on the spot. Returns False if he met an edge, got stuck or allowed() became false.

        He brakes before he gets there, by as far as he has lately run on after being told to stop. Until he stopped when he was
        there, ran on about 5 degrees, turned back, ran on again, and so on: up to 4 turns for one.
        """
        if self.called():
            raise Called
        sign, far = math.copysign(1, angle), abs(angle)
        slowest = TURN_SPEED if far > math.radians(6) else TURN_SPEED * 0.7
        top = max(slowest, min(self.turn_cruise, math.radians(120)) if self.gentle() else self.turn_cruise)
        rate = told = min(top, max(slowest, 5.0 * far))
        last = self.cli.pose.rotation.angle_z.radians
        turned = 0.0
        began = time.monotonic()
        mark, by, gaps = began + 1.1, 0.0, self.waited  # he's slow to get going: 6 degrees in the first 0.9 s is usual (a14, where this ended a run)
        end, waited = began + far / TURN_SPEED * 2 + 1, self.waited
        try:
            if not self.start("turn", -sign * rate * 45.0 / 2, sign * rate * 45.0 / 2):
                self.check()
                self.turn_ended = f"edge, sensor {self.cliff_raw}"
                return False
            while True:
                time.sleep(0.01)
                self.check()
                if self.called():
                    raise Called
                # on_state clears moving when it stops him, so a brief edge reading still counts here.
                if self.edge or self.moving is None:
                    self.check()
                    self.turn_ended = f"edge, sensor {self.cliff_raw}"
                    return False
                if not allowed():
                    self.turn_ended = "fence"
                    return False
                if time.monotonic() - (self.waited - waited) > end:
                    self.turn_ended = "too slow"
                    return False
                now = self.cli.pose.rotation.angle_z.radians
                turned += sign * math.atan2(math.sin(now - last), math.cos(now - last))
                last = now
                # Up against something he hardly turns. He used to push for up to 10 s, which threw his place on the map right off (a block he held
                # against the monitor). Only with a block up (gentle), as he does start slowly and stick by himself now and then.
                if self.waited != gaps:  # he was out of touch, so what he last said about his heading was old
                    mark, by, gaps = time.monotonic(), turned, self.waited
                if time.monotonic() - mark > 0.9:
                    if self.gentle() and far > math.radians(15) and turned - by < 0.12 * told * 0.9:
                        self.turn_ended = "blocked"
                        self.stuck = f"{math.degrees(turned - by):.0f} degrees in 0.9 s, told {math.degrees(told):.0f} a second, {math.degrees(turned):.0f} of {math.degrees(far):.0f} done"
                        return False
                    mark, by = time.monotonic(), turned
                # What will be left once he has answered. He can't run on for longer than he has been going, or he'd hardly start a small turn.
                left = far - turned - told * min(self.coast, time.monotonic() - began)
                if left <= 0:
                    break
                rate = min(top, max(slowest, 6.0 * left))
                if rate < told * 0.9 or rate == slowest != told:
                    told = rate
                    if not self.start("turn", -sign * rate * 45.0 / 2, sign * rate * 45.0 / 2):
                        self.check()
                        self.turn_ended = f"edge, sensor {self.cliff_raw}"
                        return False
        finally:
            self.stop()
        self.turn_ended = "done"
        self.run_on(last, turned, sign, told)
        return True

    def tiny_turn(self, angle: float, allowed=lambda: True) -> bool:
        """The last few degrees of lining up with a block. Just as turn() was until: he stops once he's there and runs on a little, which
        whoever calls this has already allowed for (centre_on() in block_play.py). turn() brakes so early that he would hardly move."""
        if self.called():
            raise Called
        wheel = TURN_SPEED * 45.0 / 2 * math.copysign(1, angle)
        last, turned = self.cli.pose.rotation.angle_z.radians, 0.0
        end, waited = time.monotonic() + abs(angle) / TURN_SPEED * 2 + 1, self.waited
        try:
            if not self.start("turn", -wheel, wheel):
                self.check()
                self.turn_ended = f"edge, sensor {self.cliff_raw}"
                return False
            while abs(turned) < abs(angle):
                time.sleep(0.02)
                self.check()
                if self.called():
                    raise Called
                if self.edge or self.moving is None:
                    self.check()
                    self.turn_ended = f"edge, sensor {self.cliff_raw}"
                    return False
                if not allowed():
                    self.turn_ended = "fence"
                    return False
                if time.monotonic() - (self.waited - waited) > end:
                    self.turn_ended = "too slow"
                    return False
                now = self.cli.pose.rotation.angle_z.radians
                turned += math.atan2(math.sin(now - last), math.cos(now - last))
                last = now
            self.turn_ended = "done"
            return True
        finally:
            self.stop()

    def run_on(self, last: float, turned: float, sign: float, rate: float) -> None:
        """Wait until he has stopped, and learn how far he ran on: a little under 0.1 s' worth, but it depends on the Wi-Fi and the desk."""
        began, still, extra = time.monotonic(), time.monotonic(), 0.0
        while time.monotonic() - still < 0.07 and time.monotonic() - began < 0.4:
            time.sleep(0.01)
            now = self.cli.pose.rotation.angle_z.radians
            step = math.atan2(math.sin(now - last), math.cos(now - last))
            if abs(step) > 0.002:
                still = time.monotonic()
            extra, last = extra + sign * step, now
        if turned > math.radians(5):  # in a shorter one he never gets up to speed
            self.coast += 0.25 * (max(0.0, min(0.25, extra / rate)) - self.coast)


def get_ready(cli, parked: bool = False, lift: float = 32.0) -> Driver:
    """parked: he is on his charger, where his edge sensor may not see the desk."""
    driver = Driver(cli)
    cli.conn.send(EnableStopOnCliff(enable=True))  # his own reflex, on top of ours
    cli.set_lift_height(lift)
    cli.set_head_angle(0.1, max_speed=3.0)
    time.sleep(1.0)
    driver.check()
    if driver.cliff_raw is None or (driver.edge and not parked):
        raise StopRun("he can't see solid ground in front of him")
    return driver


def edge_test(cli) -> None:
    """One straight run up to an edge, then back a little. No turning."""
    driver = get_ready(cli)
    why, gone = driver.travel("forward", EDGE_TEST_MM)
    print(f"forward {gone:.0f} mm: {why}   sensor {driver.cliff_raw}", flush=True)
    if why != "edge":
        raise StopRun("he didn't find an edge")
    time.sleep(3)  # time to see how far over he is
    back, moved = driver.travel("back", min(BACK_UP_MM, gone))
    print(f"back {moved:.0f} mm: {back}   sensor {driver.cliff_raw}", flush=True)
    if driver.edge:
        raise StopRun("he is still at the edge after backing up")


def explore(cli, seconds: float) -> None:
    driver = get_ready(cli)
    end = time.monotonic() + seconds
    stuck = 0
    while time.monotonic() < end:
        why, gone = driver.travel("forward", random.uniform(60, MAX_LEG_MM))
        print(f"forward {gone:.0f} mm: {why}", flush=True)
        time.sleep(0.3)
        if why == "done":
            stuck = 0
            angle = math.radians(random.uniform(-50, 50))
        else:
            stuck = stuck + 1 if gone < 10 else 0
            if stuck >= 3:
                raise StopRun("he is stuck")
            back, moved = driver.travel("back", min(BACK_UP_MM, gone))
            print(f"  back {moved:.0f} mm: {back}", flush=True)
            time.sleep(0.3)
            if driver.edge:
                raise StopRun("he is still at the edge after backing up")
            angle = math.radians(random.choice((-1, 1)) * random.uniform(100, 170))
        if not driver.turn(angle):
            print("  turn cut short", flush=True)
            if driver.edge:
                raise StopRun("he found an edge while turning")
        time.sleep(0.3)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--floor", action="store_true", help="he is on the floor, away from stairs")
    parser.add_argument("--edge-test", action="store_true", help="drive straight to one edge, back up, stop")
    parser.add_argument("--seconds", type=float, default=30)
    args = parser.parse_args()
    if not args.floor:
        print("Not driving. This is for the floor only: put him on the floor, away from stairs, and add --floor.")
        return 2
    if not on_cozmo_network():
        print("FAIL: this PC is not on Cozmo's Wi-Fi.")
        return 2
    try:
        with talking_lock(wait=10), robot(allow_wheels=True) as cli:
            try:
                time.sleep(0.5)
                if cli.robot_on_charger:
                    print("Not driving: take him off his charger first.")
                    return 2
                if args.edge_test:
                    edge_test(cli)
                else:
                    explore(cli, min(args.seconds, MAX_SECONDS))
                print("Finished.")
            except StopRun as e:
                print(f"Stopped: {e}.")
                return 1
            except KeyboardInterrupt:
                print("Stopped by you.")
            finally:
                for _ in range(3):
                    cli.stop_all_motors()
                    time.sleep(0.1)
                print(f"Battery: {cli.battery_voltage:.2f} V")
    except OSError:
        print("FAIL: Cozmo is busy. Close the listener first.")
        return 3
    except pycozmo.exception.PyCozmoException as e:
        print(f"FAIL: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
