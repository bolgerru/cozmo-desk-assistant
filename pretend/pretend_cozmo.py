"""A pretend Cozmo on a pretend desk, to try his driving code without him. Nothing here talks to the real one, and none of his real files is touched.

  .venv\\Scripts\\python.exe pretend\\pretend_cozmo.py outing --all             six desks side by side, 6 minutes of wandering each, then a summary
  .venv\\Scripts\\python.exe pretend\\pretend_cozmo.py stack --layout 1 --profile
  ... outing --say "60=What's the time?" "90=Go home."                       spoken by the offline voice, heard by the real wake phrase and Whisper
  ... day --minutes 20 --lamp 0:on,7:off,10:on --slip-at 3                    all day by himself: out, home when low, charge, out again
  ... rescue --at 36 -17 80 --wrong 3 -2 6                                    stopped there, with his map this far out (cm, cm, degrees)
  ... corner                                                                  shut in behind two blocks
  ... looks --minutes 3                                                       reads the logo from spots off to one side: how far out is he?

Written during the night, when it found most of the bugs. It shows whether his choices make sense, not real times or real grip: his real wheels,
camera and hooks are worse than these. At most six at once, as the real one's connection needs the processor too. Each run's output is kept in the folder it prints.
"""

import argparse
import contextlib
import json
import math
import os
import pathlib
import queue
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = pathlib.Path(__file__).resolve().parent
PROJECT = HERE.parent
sys.path.insert(0, str(PROJECT))
os.environ["JARVIS_NO_CARD"] = "1"
# Blocks on the desk: mm out from where his middle is when parked (45 less than from the charger's front), mm to the owner's right, how they are turned, number. 5 has none.
LAYOUTS = (
    ((305, 10, 0.0, 2), (365, -30, 0.1, 3)),  # the real desk, 25 Dec
    ((280, -60, 0.3, 2), (330, 40, -0.2, 3)),
    ((300, -150, 0.4, 2), (310, 20, 0.0, 3)),
    ((340, -100, 0.1, 2), (260, 30, 0.5, 3)),
    (),
    ((350, -20, 0.0, 2), (250, -200, 0.4, 3)),
    ((265, -10, 0.0, 2), (365, -30, 0.1, 3)),  # for "corner"
    ((364, -76, -0.86, 2), (315, -30, -0.51, 3)),  # the real desk, 25 Dec 09:08: 2 is corner-on near the edge, 3 in front of it
    ((335, -55, 0.12, 2), (335, -55, 0.12, 3)),  # the real desk, 25 Dec 10:55, for --options '{"top": 3}': his stack, with the monitor where he'd stand
)

parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
parser.add_argument("mode", choices=("outing", "stack", "day", "rescue", "corner", "looks"))
parser.add_argument("--all", action="store_true", help="layouts 1 to 6 side by side, then a summary")
parser.add_argument("--layout", type=int, default=1, choices=range(1, len(LAYOUTS) + 1))
parser.add_argument("--seed", type=int, default=1, help="another number, other luck. Runs side by side each need their own: it names their folder")
parser.add_argument("--minutes", type=float, default=6)
parser.add_argument("--moves", default='[{"do":"stack"},{"do":"home"}]', help="for stack: other moves to try")
parser.add_argument("--say", nargs="+", action="extend", default=[], metavar="SECONDS=WORDS")
parser.add_argument("--app", nargs="+", action="extend", default=[], metavar="SECONDS=MOVES", help='orders from the phone app, e.g. \'30=[{"do":"forward","cm":10}]\'')
parser.add_argument("--lamp", default="0:on", help="for day: when the room is lit, in minutes")
parser.add_argument("--phone", help="for day: when the owner's phone comes off its charger and goes on it, in minutes, e.g. 2:off. It has been on for 5 hours")
parser.add_argument("--drain", type=float, default=0.0009, help="for day: volts every quarter second. The real one loses about 0.00004")
parser.add_argument("--nose", type=float, default=16.0, metavar="MM", help="how much nearer his front he really turns with a block up. 0: he doesn't")
parser.add_argument("--unaware", action="store_true", help="he doesn't know that, nor that he slides as he turns, as before he learned them")
parser.add_argument("--slip-at", type=float, help="for day: his wheels slip badly after this many minutes")
parser.add_argument("--slip", type=float, nargs=3, default=(25, -30, 12), metavar=("MM_OUT", "MM_RIGHT", "DEGREES"))
parser.add_argument("--at", type=float, nargs=3, default=(36, -17, 80), metavar=("OUT", "RIGHT", "FACING"))
parser.add_argument("--wrong", type=float, nargs=3, default=(3, -2, 6), metavar=("OUT", "RIGHT", "DEGREES"))
parser.add_argument("--why", default="there isn't room to turn here", help="for rescue: what stopped him")
parser.add_argument("--options", default="{}", help='JSON: {"slips": 1} lifts that slip, {"drop": 5} it falls off after 5 s, {"picked_up": 60}, {"move": [30, 0, 280, 40]}, "blocks": [[353, -57, 0.1, 2]]} (as in LAYOUTS), {{"blind": 1}, {"unread": 0.5} misses that share of the symbols, {"shove": [40, 45, 0]} slips that far out and right after 40 s, {"slide": [2, -2.3]} mm he slides out and right for each radian he turns')
parser.add_argument("--profile", action="store_true", help="where his time went")
ASKED = parser.parse_args()
OPT = json.loads(ASKED.options)
OUTPUT = pathlib.Path(tempfile.gettempdir()) / "pretend_cozmo"
OUTPUT.mkdir(exist_ok=True)


def everything() -> int:
    """--all: this script once for each layout, then a line on each."""
    given = [part for part in sys.argv[1:] if part != "--all"]
    runs = []
    for number in range(1, 7):
        path = OUTPUT / f"{ASKED.mode}_{ASKED.seed}_{number}.txt"
        with open(path, "w", encoding="utf-8") as out:
            runs.append((path, subprocess.Popen([sys.executable, "-u", __file__, *given, "--layout", str(number), "--seed", str(ASKED.seed * 100 + number)], stdout=out, stderr=out,
                                                env={**os.environ, "PYTHONIOENCODING": "utf-8"})))
    good = 0
    for number, (path, run) in enumerate(runs, 1):
        run.wait()
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        result = next((line for line in lines if line.startswith("RESULT")), "RESULT none: it crashed")
        good += "docked True" in result
        print(f"{number}: {result[7:120]}")
        for line in lines:
            if line.startswith(("Stopped:", "Traceback", "REAL FILES", "   PUSHED")) or "STACKED" in line or "he was lost" in line:
                print("     " + line.strip()[:150])
    print(f"{good} of 6 ended on the charger. Everything they printed is in {OUTPUT}")
    return 0 if good == 6 else 1


if ASKED.all:
    sys.exit(everything())

WORK = OUTPUT / f"work_{ASKED.mode}_{ASKED.seed}_{ASKED.layout}"
shutil.rmtree(WORK, ignore_errors=True)  # made by an earlier run of this script
(WORK / "camera_log").mkdir(parents=True)
(WORK / "learned.json").write_text(json.dumps({"turn_scales": [1.035, 1.03, 1.04, 1.036, 1.034], "near_turns": [4.4, 4.5, 4.6], "calibrated": [time.time()]}), encoding="utf-8")
SHARED = ("battery.jsonl", "light.jsonl", "alive_state.json", "charge.jsonl")  # the program on the real one may be writing these


def real_files() -> dict:
    return {p: p.stat().st_mtime for folder in (PROJECT, PROJECT / "camera_log") for p in folder.glob("*.json*") if p.name not in SHARED}


REAL = real_files()

import cozmo_marker
cozmo_marker.PICTURES = WORK / 'camera_log'
if OPT.get('stacked'):  # [top, bottom, x, y, way]: a stack he built on an earlier run, and remembers. x and y are of the side he'd meet
    (WORK / 'camera_log').mkdir(parents=True, exist_ok=True)
    (WORK / 'camera_log' / 'stack.json').write_text(json.dumps(dict(stack=OPT['stacked'][:2], place=OPT['stacked'][2:], at=time.time())))
import numpy as np, cv2, pycozmo, cozmo_desk as k, charger_logo as L
from cozmo_explore import StopRun
from PIL import Image
from pycozmo import protocol_encoder as pe
from pycozmo.camera import CameraConfig
seed, err = ASKED.seed, 0.015
rnd = random.Random(seed)
random.seed(seed)
DEPTH = 85
SLIDE = OPT.get("slide") or [v * random.Random(ASKED.seed + 7).uniform(0.7, 1.3) for v in (2.0, -2.3)]  # mm out and right for each radian he turns on the spot, as the real one does
SLIP = 0.6  # how much of a turn of his wheels moves him on the ramp
cli = pycozmo.Client()
w = [0.0, 0.0]
cam = [False]
docked = [True]
hits = [0.0]
m = dict(front=999.0, right=999.0, mon=999.0)
# Where he really is: mm out from the charger's front, mm to the owner's right, and his heading. P is where his wheels say he is.
T = [-82.0, rnd.uniform(-2, 2), math.radians(rnd.uniform(-2, 2))]
P = [0.0, 0.0, 0.0]
sd, sa = 0.958 + rnd.uniform(-err, err), 1.035  # what he really does for each mm and degree he counts
cli.camera_config = CameraConfig(289, 285, 160, 120, 58, 45, 1, 60, 1, 4)
bg = cv2.imread(str(HERE / 'logo_real.png'), 0)  # a picture of the real charger from about 25 cm, if there is one
if bg is None:
    bg = np.tile(np.linspace(35, 60, 240)[:, None], (1, 320)).astype(np.uint8)
bg[138:182, 160:214] = bg[190:234, 160:214]
HD = [0.0]
HN = [0.0]
LAN = [-0.198]
pad = 60
art = np.full((L.H + 2 * pad, L.W + 2 * pad), 12, np.uint8)
art[pad:-pad, pad:-pad] = (L.LOGO * np.linspace(0.13, 0.27, L.W)[None] + 10).astype(np.uint8)
VB = [4.0]
T00 = time.time()
PK = [False]
spin = [0.0, 0.0]
reflex = [True]

# Everything he is told to do ends up here instead of on the Wi-Fi.

def CL():
    over = T[0] + 45 + 25 * math.cos(T[2]) > k.FRONT_EDGE or T[1] + 25 * math.sin(T[2]) > k.RIGHT_EDGE + OPT.get("more_right", 0)
    return 1 if -75 < T[0] < -5 and abs(T[1]) < 60 or over else 875

def send(p):
    if isinstance(p, pe.EnableStopOnCliff):
        reflex[0] = bool(p.enable)
    if isinstance(p, pe.SetHeadAngle):
        HD[0] = p.angle_rad
    if isinstance(p, pe.DriveWheels):
        w[:] = [p.lwheel_speed_mmps, p.rwheel_speed_mmps]
    elif isinstance(p, pe.StopAllMotors):
        w[:] = [0.0, 0.0]
    elif isinstance(p, pe.EnableCamera):
        cam[0] = p.image_send_mode == pe.ImageSendMode.Stream
cli.conn.send = send
nrng = np.random.default_rng(seed)

def pic():
    """What his camera would see: a real picture of the charger, with its logo drawn where it would be from here."""
    c, s = (math.cos(T[2]), math.sin(T[2]))
    cx, cy = (T[0] + 18 * c, T[1] + 18 * s)
    h, wd = art.shape
    fix = L.SIZE_FIX / L.SCALE
    hw, hh = (wd / 2 * fix, h / 2 * fix)
    lx = -45 - DEPTH
    ys = np.array([-hw, hw, hw, -hw])
    zs = np.array([-hh, -hh, hh, hh]) + 12
    dx, dy = (lx - cx, ys - cy)
    Z = dx * c + dy * s
    X = dx * s - dy * c
    im = bg.copy()
    if Z.min() > 20:
        uv = np.stack([289 * X / Z + 160, 285 * zs / Z + 120], 1).astype(np.float32)
        M = cv2.getPerspectiveTransform(np.float32([[0, 0], [wd, 0], [wd, h], [0, h]]), uv * 4 + 1.5)
        b = cv2.warpPerspective(art, M, (1280, 960))
        mk = cv2.warpPerspective(np.full_like(art, 255), M, (1280, 960))
        im = cv2.resize(np.where(mk > 0, b, cv2.resize(bg, (1280, 960))), (320, 240), interpolation=cv2.INTER_AREA)
    return Image.fromarray(np.clip(cv2.GaussianBlur(im, (0, 0), 0.7) + nrng.normal(0, 2, im.shape), 0, 255).astype(np.uint8))

def loop():
    """Moves him, 33 times a second: wheels that slip and turn a little too far, the ramp, and the reports he sends."""
    last = time.time()
    while True:
        time.sleep(0.03)
        if reflex[0] and CL() == 1 and (sum(w) > 0):
            w[:] = [0.0, 0.0]
        now = time.time()
        dt = min(now - last, 0.1)
        last = now
        spin[0] += (w[0] - spin[0]) * 0.45
        spin[1] += (w[1] - spin[1]) * 0.45
        l, r = [0.0 if abs(v) < 2 else v for v in spin]
        if T[0] < -DEPTH + 30 and l + r < 0:
            good = abs(T[1] - 1) < 8 and abs(math.atan2(math.sin(T[2]), math.cos(T[2]))) < math.radians(6)
            if not good:
                l = r = 0
            elif T[0] <= -DEPTH + 4:
                docked[0] = True
            slip = 0.0 if docked[0] or not good else SLIP
        else:
            slip = 1.0
        if l + r > 0:
            docked[0] = False
            c, s = (math.cos(T[2]), math.sin(T[2]))
            if any((T[0] + 45 * c - f * s < -45 and abs(T[1] + 45 * s + f * c) < 50 for f in (-29, 0, 29))) and c < 0:
                slip = 0.0
                hits[0] += dt
        v = (l + r) / 2 * dt
        o = (r - l) / 45 * dt
        was = (*T[:3], P[2])
        for Q, a, b in ((P, 1, 1), (T, sd, sa)):
            if Q is T and globals().get('held', [None])[0] is not None:  # nose-heavy
                T[0] += ASKED.nose * (math.cos(T[2]) - math.cos(T[2] + o * b))
                T[1] += ASKED.nose * (math.sin(T[2]) - math.sin(T[2] + o * b))
            Q[2] += o * b
            if Q is T and slip == 1.0 and l * r < 0:
                T[0] += SLIDE[0] * abs(o * b)
                T[1] += SLIDE[1] * abs(o * b)
            g = slip if Q is T else 1.0
            Q[0] += v * a * g * math.cos(Q[2])
            Q[1] += v * a * g * math.sin(Q[2])
        if globals().get('held', [None])[0] is not None:  # the monitor stops a block he holds, and his treads slide
            ends = [(T[0] + fx * math.cos(T[2]) - fy * math.sin(T[2]), T[1] + fx * math.sin(T[2]) + fy * math.cos(T[2])) for fx in (47, 92) for fy in (-23, 0, 23)]
            close = min(max(X - (k.MONITOR_OUT - 45), Y + k.MONITOR_LEFT) for X, Y in ends)
            m['held'] = min(m.get('held', 999), close)
            if close < 0:
                T[0], T[1], T[2], P[2] = was
                if time.time() - m.get('hit', 0) > 2:
                    print(f"   HELD BLOCK HIT THE MONITOR at {T[0]:.0f}, {T[1]:.0f}, facing {math.degrees(T[2]):.0f}", flush=True)
                m['hit'] = time.time()
        for fx, fy in ((45, 29), (45, -29), (-45, 29), (-45, -29), (0, 29), (0, -29)):
            X = T[0] + fx * math.cos(T[2]) - fy * math.sin(T[2])
            Y = T[1] + fx * math.sin(T[2]) + fy * math.cos(T[2])
            m['front'] = min(m['front'], k.FRONT_EDGE - 45 - X)
            m['right'] = min(m['right'], k.RIGHT_EDGE - Y)
            gap = max(X - (k.MONITOR_OUT - 45), Y + k.MONITOR_LEFT)
            if gap < min(8, m['mon'] - 2):
                print(f"   NEAR THE MONITOR, {gap:.0f} mm, at {T[0]:.0f}, {T[1]:.0f}, facing {math.degrees(T[2]):.0f}", flush=True)
            m['mon'] = min(m['mon'], gap)
        HN[0] += max(-0.15, min(0.15, HD[0] - HN[0]))
        LAN[0] += max(-0.15, min(0.15, math.asin(max(-1, min(1, (globals().get('lift', [32.0])[0] - 45) / 66))) - LAN[0]))
        p = pe.RobotState(head_angle_rad=HN[0], pose_x=P[0] + 50, pose_y=P[1] - 20, pose_angle_rad=math.atan2(math.sin(P[2]), math.cos(P[2])), battery_voltage=VB[0], lift_height_mm=LAN[0], lwheel_speed_mmps=l, rwheel_speed_mmps=r, status=(4096 if docked[0] and time.time() - T00 > 1.3 else 0) | (int(k.RobotStatusFlag.IS_PICKED_UP) if PK[0] else 0), pose_pitch_rad=math.radians(globals().get('reared', lambda: 0.0)() + (-15 if -75 < T[0] < -10 and abs(T[1]) < 60 else 0)), cliff_data_raw=(CL(), 0, 0, 0))
        cli._on_robot_state(cli, p)
        cli.dispatch(pe.RobotState, cli, p)
was = [False]
hold = [0]
srnd = random.Random(seed + 99)

def camloop():
    """His camera, with the pauses the real one has after he stops."""
    while True:
        time.sleep(0.066)
        moving = any(w)
        if was[0] and (not moving) and (srnd.random() < 0.25):
            hold[0] = time.time() + 2.4
        was[0] = moving
        if cam[0] and time.time() > hold[0]:
            cli.dispatch(pycozmo.event.EvtNewRawCameraImage, cli, pic())
threading.Thread(target=loop, daemon=True).start()
threading.Thread(target=camloop, daemon=True).start()
time.sleep(0.15)
k.LEARNED = WORK / 'learned.json'
if ASKED.unaware:
    k.NOSE_HEAVY, k.SLIDE, k.PARK_AIM = 0.0, (0.0, 0.0), 9.0
import os, queue
from collections import deque
import cozmo_alive as a, cozmo_listen as li
import jarvis_rest
li.rest = jarvis_rest.Rest(None)
import cozmo_learn, block_games
cozmo_learn.learner.path = WORK / 'skills.jsonl'
cozmo_learn.learner.ways.clear()
block_games.PRACTICE_LOG = WORK / 'practice.jsonl'
# None of his real files: he learns from them, and the program running on the real one reads them.
a.BATTERY_LOG, a.STATE_FILE, a.STOP_FILE, a.HOME_FILE = (WORK / name for name in ('battery.jsonl', 'alive_state.json', 'alive.stop', 'alive.home'))
li.jarvis_day.TOLD, li.jarvis_tricks.TOLD = WORK / 'jarvis_day.json', WORK / 'tricks_told.json'
if ASKED.phone:
    li.jarvis_home.POWER = WORK / 'phone_power.json'
    li.jarvis_home.POWER.write_text(json.dumps({"plugged": True, "at": time.time() - 5 * 3600}), encoding="utf-8")
li.events = li.Coming(lambda: None)  # a made-up calendar, or his own look-up would start a real Claude
li.events.read, li.events.next_look = time.time() + 7 * 24 * 3600, float("inf")
li.events.events = [(time.time() + 4 * 3600, "Statistics lecture", "a")]
li.events.recent = {"a": (time.time() + 4 * 3600, time.time() + 5 * 3600, "Statistics lecture")}
li.alarms = li.jarvis_alarms.Alarms(None)
li.when, li.repeats = li.When(None), li.Repeats(None)
li.jarvis_nudge.OUTBOX = WORK / 'nudge.jsonl'
li.timers, li.notes, li.loudness = li.extras.Timers(None), li.Notes(WORK / 'notes.json'), li.Volume(WORK / 'volume.json')
li.study = li.Study(li.rest, None, WORK / 'study.jsonl')
wake, wh = li.load_models()
audio = queue.Queue()
CALLS = []  # (after how many seconds, what is said to him, its sound)
for number, said in enumerate(ASKED.say):
    after, _, text = said.partition('=')
    li.make_speech(f'Hey Jarvis. {text}', WORK / f'said_{number}.wav')
    CALLS.append((float(after), text, list(li.wav_blocks(WORK / f'said_{number}.wav'))))
li.on_command = a.orders.hear
import jarvis_link
jarvis_link.MAY_MOVE = True  # only here: nothing listens on a port in a pretend run


def app_orders() -> None:
    for after, _, moves in sorted((asked.partition("=") for asked in ASKED.app), key=lambda p: float(p[0])):
        time.sleep(max(0.0, t0 + float(after) - time.time()))
        print(f"   [{time.time() - t0:.0f}s] TAPPED in the app: {moves} {a.link.ask(json.loads(moves), False)}, he is really at out {(T[0] + 45) / 10:.0f} right {T[1] / 10:.0f}", flush=True)


t0 = time.time()

def moving():
    return any(w)

def mic():
    todo = []
    calls = CALLS[:]
    nxt = time.time()
    while True:
        nxt += 0.08
        time.sleep(max(0, nxt - time.time()))
        e = time.time() - t0
        if calls and e > calls[0][0]:
            _, text, sound = calls.pop(0)
            todo = list(sound)
            print(f'[{e:.0f}s] SAID {text!r}, wheels moving: {moving()}', flush=True)
        audio.put(todo.pop(0) if todo else np.zeros(li.BLOCK, np.int16))
threading.Thread(target=mic, daemon=True).start()
li.ask_claude = lambda c, question, h: (print(f'[{time.time() - t0:.0f}s] ASKED: {question!r} | wheels moving: {moving()} | {li.doing[:45]}', flush=True), time.sleep(1), 'Here is a pretend answer.')[-1]
li.speak = lambda cli, wav, sec, intr=None, *more, **kw: (print(f'   [{time.time() - t0:.1f}s]', end='') or print(f'   speaking: heading {math.degrees(T[2]) % 360 - 360:.0f}, seat at {math.degrees(math.atan2(-300 - T[1], 755 - T[0])):.0f}', flush=True), time.sleep(2.5), True)[2]
a.key = lambda: ''
a.GESTURE_EVERY = (3, 8)
gest = []
for n in ('look_about', 'stretch', 'wiggle', 'yawn'):
    f = getattr(a.Character, n)
    setattr(a.Character, n, lambda self, f=f, n=n: (gest.append(n), f(self))[1])
if 'picked_up' in OPT:
    threading.Timer(OPT['picked_up'], lambda: PK.__setitem__(0, True)).start()
PATH = [(0, -300), (38, -650), (48, -300), (56, 0)]

def owner():
    e = time.time() - t0
    return [y for s, y in PATH if e >= s][-1]

def look(self, seconds=0.9, settle=0.3, single=False):
    time.sleep(settle + 0.25)
    b = math.atan2(owner() - T[1], 700 - k.REAR - T[0]) - T[2]
    b = math.atan2(math.sin(b), math.cos(b))
    ok = abs(b) < math.radians(27)
    return (b, 0.02) if ok else None
a.FaceFinder.look = look
BL = [list(block) for block in OPT.get('blocks', LAYOUTS[ASKED.layout - 1])]
a.Character.out_now = tuple(sorted(b[3] for b in BL)) or (2, 3)  # as --blocks does: he is told which are on the desk

li.think_order = lambda c, question: None
li.take_order = a.orders.take
TOWED = [None]
TOPN = [0]
SLIPS = [OPT.get('slips', 0)]  # this many lifts slip off
held = [None]
lift = [32.0]  # its height in mm
stacked = ['top' in OPT]
TOPN[0] = OPT.get('top', 0)
brnd = random.Random(seed + 5)

def rel(b):
    dx, dy = (b[0] - T[0], b[1] - T[1])
    c, s = (math.cos(T[2]), math.sin(T[2]))
    return (dx * c + dy * s, dx * s - dy * c)

def yawoff(b):
    d = b[2] - T[2]
    return math.remainder(d, math.pi / 2)
_send = cli.conn.send

low = [99.0]
TOLD = [False]  # whether he has felt the weight of two yet
DIP = [0.0, 0.0]  # degrees his front dips from lifting two at once, and since when
over = [False]  # whether his lift came down from above, so that it can be on top of a block

def reared():
    """How far his front is up, in degrees, from pressing his lift on the top of a block he has reached over (chin-ups)."""
    if DIP[1]:
        gone = time.time() - DIP[1]
        PK[0] = DIP[0] > 3 and gone > 0.2  # his lift here goes up in 0.2 s, not 1 s, so he tips sooner too
        return -min(DIP[0], gone * 40)
    if over[0] and held[0] is None and 53 < lift[0] < 71 and any(40 < rel(b)[0] < 73 and abs(rel(b)[1]) < 20 for b in BL):
        low[0] = min(low[0], lift[0])
        return max(0.8 * (71 - lift[0]), min(0.8 * (71 - low[0]), 0.8 * (75 - lift[0])))  # his hooks stick, so he comes down later than he went up (a9)
    if held[0] is None and 71 <= lift[0] < 75 and low[0] < 71:
        return 0.8 * (75 - lift[0])
    low[0] = 99.0
    return 0.0

def send2(p):
    _send(p)
    if isinstance(p, pe.SetLiftHeight):
        h = p.height_mm
        if (h > 85 or h == 52.0) and lift[0] < 40 and (held[0] is None):
            for b in BL:
                if stacked[0] and b[3] == TOPN[0]:
                    continue
                f, rt = rel(b)
                y = math.degrees(yawoff(b))
                good = 66 < f < 76 and abs(rt) < 2.5 and (abs(y) < 9)
                if good and stacked[0] and any(o is not b and o[3] == TOPN[0] and math.dist(o[:2], b[:2]) < 35 for o in BL):
                    print('   LIFTED TWO AT ONCE, so he tips on to his nose', flush=True)
                    DIP[:], TOLD[0] = [7.0, time.time()], True
                    break
                if f < 110 and abs(rt) < 45:
                    print(f"   LIFT: centre {f:.0f} ahead, {rt:+.0f} across, {y:+.0f} deg -> {('HELD' if good else 'missed')}", flush=True)
                if good and f < 110:
                    if SLIPS[0]:
                        SLIPS[0] -= 1
                        print('   (slipped off the lift)')
                    else:
                        held[0] = b
        if h > 85 and 76.5 < lift[0] < 86 and (held[0] is None) and stacked[0]:
            b = next((o for o in BL if o[3] == TOPN[0]))
            f, rt = rel(b)
            y = math.degrees(yawoff(b))
            good = 64 < f < 78 and abs(rt) < 2.5 and (abs(y) < 9)
            print(f"   TOP LIFT: centre {f:.0f} ahead, {rt:+.0f} across, {y:+.0f} deg -> {('HELD' if good else 'missed')}", flush=True)
            if good:
                held[0] = b
                stacked[0] = False
        if h == 44.0 and lift[0] < 40:
            for b in BL:
                f, rt = rel(b)
                if 64 < f < 76 and abs(rt) < 9 and (abs(math.degrees(yawoff(b))) < 9) and (not (stacked[0] and b[3] == TOPN[0])):
                    TOWED[0] = b
                    print('   HOOKED', [round(v) for v in b[:2]], flush=True)
        if h == 32.0 and DIP[1]:
            print(f'   (he set the two down after {time.time() - DIP[1]:.1f} s)', flush=True)
            threading.Timer(0.6, lambda: (DIP.__setitem__(slice(None), [0.0, 0.0]), PK.__setitem__(0, False))).start()
        if h == 32.0 and TOWED[0]:
            print('   UNHOOKED', [round(v) for v in TOWED[0][:2]], flush=True)
            TOWED[0] = None
        if h == 45.0 and lift[0] > 85:
            for b in BL:
                f, rt = rel(b)
                if 60 < f < 80 and abs(rt) < 12:
                    print('   PRESSED the top', flush=True)

                    def tip(b=b, h_=T[2]):
                        time.sleep(1.5)
                        b[0] -= 45 * math.cos(h_)
                        b[1] -= 45 * math.sin(h_)
                        b[4] = 1
                        print('   (tipped over)', flush=True)
                    threading.Thread(target=tip, daemon=True).start()
        if held[0] is not None and h < 74 and (h != 52.0):
            b = held[0]
            under = [o for o in BL if o is not b and math.dist(o[:2], b[:2]) < 40]
            if h > 60 and len(under) == 2:  # across two side by side: it must rest on 10 mm or more of each
                dx = [(o[0] - b[0]) * -math.sin(b[2]) + (o[1] - b[1]) * math.cos(b[2]) for o in under]
                deep = [abs((o[0] - b[0]) * math.cos(b[2]) + (o[1] - b[1]) * math.sin(b[2])) for o in under]
                stacked[0] = min(dx) * max(dx) < 0 and max(map(abs, dx)) < 34 and max(deep) < 14
                print(f"   RELEASE across two: {[round(d) for d in dx]} mm to the sides, {[round(d) for d in deep]} mm out -> {('PYRAMID' if stacked[0] else 'FELL')}", flush=True)
            elif h > 60:
                stacked[0] = bool(under) and math.dist(under[0][:2], b[:2]) < 14
                print(f"   RELEASE high: {[round(math.dist(o[:2], b[:2])) for o in under]} mm off -> {('STACKED' if stacked[0] else 'FELL')}", flush=True)
            else:
                print('   SET DOWN at', [round(v) for v in b[:2]], flush=True)
                for o in BL:
                    if o is not b and not (stacked[0] and o[3] == TOPN[0]):
                        ex, ey = o[0] - b[0], o[1] - b[1]
                        sides = [abs(ex * math.cos(b[2]) + ey * math.sin(b[2])), abs(ey * math.cos(b[2]) - ex * math.sin(b[2]))]
                        if max(sides) < 44:
                            print(f'   CLASH with block {o[3]}: {[round(v) for v in sides]} mm off', flush=True)
            TOPN[0] = b[3]
            held[0] = None
        over[0] = h > 80 or (over[0] and h > 40)
        lift[0] = h
cli.conn.send = send2

def meddle():
    if 'move' in OPT:
        time.sleep(OPT['move'][0])
        BL[OPT['move'][1]][:2] = OPT['move'][2:4]
        print('   (you moved a block)', flush=True)

def shover():
    if 'shove' in OPT:
        time.sleep(OPT['shove'][0])
        while docked[0] or BUSY() or T[0] < 60:  # out on the desk and not handling a block
            time.sleep(0.2)
        T[0] += OPT['shove'][1]
        T[1] += OPT['shove'][2]
        print(f"   SLIPPED {OPT['shove'][1:]} WITHOUT KNOWING", flush=True)
threading.Thread(target=shover, daemon=True).start()

def dropper():
    while True:
        time.sleep(0.2)
        if held[0] is not None:
            time.sleep(OPT['drop'])
            held[0] = None
            print('   (it fell off his lift)', flush=True)
            return
threading.Thread(target=meddle, daemon=True).start()
if 'drop' in OPT:
    threading.Thread(target=dropper, daemon=True).start()
bgap = [999.0]
PU = {}

def BUSY():
    import gc
    if not CH:
        CH.extend((o for o in gc.get_objects() if isinstance(o, a.Character)))
    return CH[0].desk.busy if CH else False
CH = []

def blockloop():
    while True:
        time.sleep(0.02)
        for b in BL:
            if b is TOWED[0] or (TOWED[0] and stacked[0] and (b[3] == TOPN[0])):
                b[0] = T[0] + 69 * math.cos(T[2])
                b[1] = T[1] + 69 * math.sin(T[2])
                b[2] = T[2]
                continue
            if b is held[0]:
                b[0] = T[0] + 69 * math.cos(T[2])
                b[1] = T[1] + 69 * math.sin(T[2])
                b[2] = T[2]
                continue
            f, rt = rel(b)
            if stacked[0] and b[3] == TOPN[0]:
                yy = yawoff(b)
                ext = 22 * (abs(math.cos(yy)) + abs(math.sin(yy)))
                if 66 < lift[0] < 75 and 0 < f - ext < 41 and abs(rt) < 35:  # his lift flat against the top one: it turns square and slides back
                    dd = 41 - (f - ext)
                    b[2] -= max(-dd / 20, min(dd / 20, yy))
                    b[0] += dd * 0.6 * math.cos(T[2])
                    b[1] += dd * 0.6 * math.sin(T[2])
                    under = [o for o in BL if o is not b and math.dist(o[:2], b[:2]) < 60]
                    if not under or min(math.dist(o[:2], b[:2]) for o in under) > 24:
                        print('   THE TOP ONE WENT OVER THE EDGE OF THE STACK', flush=True)
                continue
            if 0 < f < 69 and abs(rt) < 45:
                if time.time() - PU.get(b[3], 0) > 2 and (not BUSY()):
                    print(f'   PUSHED block {b[3]}', flush=True)
                PU[b[3]] = time.time()
                dd = 69 - f
                yy = yawoff(b)
                b[2] -= max(-dd / 22, min(dd / 22, yy))
                for o in BL:
                    if stacked[0] and o[3] == TOPN[0] and math.dist(o[:2], b[:2]) < 40:
                        o[2] -= max(-dd / 22, min(dd / 22, yy))  # the top one turns with it
                b[0] += dd * math.cos(T[2])
                b[1] += dd * math.sin(T[2])
                if stacked[0]:
                    for o in BL:
                        if o[3] == TOPN[0] and math.dist(o[:2], b[:2]) < 40:
                            o[0] += dd * math.cos(T[2])
                            o[1] += dd * math.sin(T[2])
                PU['side'] = time.time()
            elif k.body_gap(*T, b[:2]) < 21 and lift[0] > 0:  # with his side or tail. Only told, never moved
                if time.time() - PU.get('side', 0) > 3:
                    print(f'   KNOCKED block {b[3]} with his side or tail', flush=True)
                PU['side'] = time.time()
            bgap[0] = min(bgap[0], k.FRONT_EDGE - 45 - b[0] - 22, k.RIGHT_EDGE - b[1] - 22)
threading.Thread(target=blockloop, daemon=True).start()
import block_play as bp

# What he makes of the blocks. The real picture reading isn't tried here, only how he acts on it.

def fs(*_a):
    """Blocks by their shape alone: nearer, further to the side and at any angle, but never which one it is."""
    out = []
    for b in BL:
        if b is held[0] or (stacked[0] and b[3] == TOPN[0]):
            continue
        f, rt = rel(b)
        f -= 40.5
        if 45 < f < 300 and abs(rt / f) < 0.62 and brnd.random() > 0.08:
            out.append((f * (1 + brnd.gauss(0, 0.03)), rt + brnd.gauss(0, 4), 0.99))
    return out
bp.block_shape.find_shapes = fs

def look_now(self, count=5, head=0.0):
    self.desk.aim_head(head)
    if not cam[0]:
        print('   LOOKED WITH HIS CAMERA OFF', flush=True)
        time.sleep(3.5)
        return [], 0
    time.sleep(0.2 + 0.15 * (count if count == 5 else 2))
    out = []
    for b in BL:
        if b is held[0] or (stacked[0] and b[3] == TOPN[0]):
            continue
        d = min(range(4), key=lambda q: -math.cos(b[2] + q * math.pi / 2 - math.atan2(b[1] - T[1], b[0] - T[0])))
        w_ = b[2] + d * math.pi / 2
        fx, fy = (b[0] - 22.5 * math.cos(w_), b[1] - 22.5 * math.sin(w_))
        f, rt = rel((fx, fy))
        f -= 18
        nearest = 57 if head < -0.1 else 67  # he read one 70 mm off in 5 pictures of 5 with his head level (a21), and he looks down for a nearer one
        if not nearest + 14 * abs(math.sin(w_ - T[2])) < f < 430 or abs(rt / f) > 0.5 or brnd.random() < 0.05 or brnd.random() < OPT.get('unread', 0):
            continue
        yw = w_ - T[2]
        f = f * (1 + brnd.gauss(0, 0.015)) + 18
        rt += brnd.gauss(0, 1.5)
        yw += math.radians(brnd.gauss(0, 2))
        x, y, h = self.desk.where()
        self.way_up[b[3]] = b[4] if len(b) > 4 else 0
        out.append(bp.Block(x + f * math.cos(h) + rt * math.sin(h), y + f * math.sin(h) - rt * math.cos(h), h + yw, b[3]))
    self.shapes = self.agreed([[s[:2] for s in fs()] for _ in range(count)]) if abs(head) < 0.01 else []
    near = lambda b: 18 + math.dist(b[:2], self.desk.where()[:2]) - 54 < 240 and abs(math.remainder(b.way - self.desk.where()[2], math.tau)) < 0.5
    self.perched = {}
    if OPT.get('blind_top') and not DIP[0] and not TOLD[0]:  # he misses the top one, as, until he has felt it
        self.tops = {b.number: [None] * 3 for b in out if near(b)}
        return (sorted(out, key=lambda b: math.dist(b[:2], T[:2])), count)
    if stacked[0] and held[0] is None and abs(head) < 0.01:
        o = next(b for b in BL if b[3] == TOPN[0])
        for b in out:
            if math.dist(b.middle(), o[:2]) < 35 and near(b):
                w_ = min((o[2] + q * math.pi / 2 for q in range(4)), key=lambda w: abs(math.remainder(w - self.desk.where()[2], math.tau))) + math.radians(brnd.gauss(0, 2.5))
                self.perched[b.number] = bp.Block(o[0] + brnd.gauss(0, 2) - 22 * math.cos(w_), o[1] + brnd.gauss(0, 2) - 22 * math.sin(w_), w_, TOPN[0])
    self.tops = {b.number: [TOPN[0]] * 3 if stacked[0] and b.number != 1 else [None] * 3 for b in out if near(b)}
    for b in out:
        if TOPN[0] in self.tops.get(b.number, []) and (not self.stacked):
            self.stacked = (TOPN[0], b.number)
            self.note(b._replace(number=TOPN[0]))
            print('   sim: he sees the stack', round(math.dist(b[:2], self.desk.where()[:2])), flush=True)
    return (sorted(out, key=lambda b: math.dist(b[:2], T[:2])), count)
a.Character.look_now = look_now
a.Character.capped = lambda self, one, other, top: [stacked[0] and TOPN[0] == top] * 4  # reading that isn't tried here

def fb(gray, matrix, symbols=None, *_more):
    out = []
    if OPT.get('blind'):
        return out
    for b in BL:
        if b is held[0] or (stacked[0] and b[3] == TOPN[0]):
            continue
        d = min(range(4), key=lambda q: -math.cos(b[2] + q * math.pi / 2 - math.atan2(b[1] - T[1], b[0] - T[0])))
        w_ = b[2] + d * math.pi / 2
        f, rt = rel((b[0] - 22.5 * math.cos(w_), b[1] - 22.5 * math.sin(w_)))
        f -= 18
        if not 72 + 14 * abs(math.sin(w_ - T[2])) < f < 430 or abs(rt / f) > 0.5 or brnd.random() < 0.25:
            continue
        out.append(dict(number=b[3], match=0.9, ahead=f * (1 + brnd.gauss(0, 0.02)), across=rt + brnd.gauss(0, 2), turned=w_ - T[2] + math.radians(4), way_up=0, low=0.0, row=FLATROW if b[3] == 1 and d == 0 else BARROW))
    return out
_B = bp.block_finder.barred()
FLATROW, BARROW = (_B.index(False), _B.index(True))
bp.block_finder.find_blocks = fb

def fn(gray, matrix, ahead, up=0.0):
    o = [(rel(b), b) for b in BL if b is not held[0]]
    o = [(f, rt) for (f, rt), b in o if 50 < f < 110 and abs(rt) < 20]
    if not o:
        return None
    f, rt = min(o)
    return (rt * (f - 40) / (f - 22) + brnd.gauss(0, 0.4), f - 40 + brnd.gauss(0, 0.7), 0.5)
bp.block_finder.frame_near = fn
bp.block_finder.askew = lambda g: False  # the pretend pictures never show what's on his lift
a.Character.may_fall = property(lambda s: (3,), lambda s, v: None)
bp.block_finder.on_top = lambda *a_: None
VA, VB_ = (np.random.default_rng(1).normal(0, 1, (60, 80)).astype(np.float32), np.random.default_rng(2).normal(0, 1, (60, 80)).astype(np.float32))

def view_up(self):
    self.cli.set_lift_height(92.0)
    self.cli.set_head_angle(0.75)
    time.sleep(1.8)
    return (VB_ if held[0] is not None else VA) + nrng.normal(0, 0.2, (60, 80)).astype(np.float32)
a.Character.view_up = view_up

def snap(self, stage, head=0.0):  # the pretend camera never draws a block on his lift, and lift_it() compares these
    self.desk.aim_head(head)
    return (VB_ if stage == 'raised' and held[0] is not None else VA) + nrng.normal(0, 0.05, (60, 80)).astype(np.float32)
a.Character.snap = snap
_lk = k.Eyes.look

def lk(self, *z, wait=0.4):
    r = _lk(self, *z)
    if abs(HN[0] - 0.1) > 0.06:
        print('   LOOKED WITH HEAD AT', round(HN[0], 2), flush=True)
        return None
    return r and (r[0], r[1], r[2] + (4.5 if r[0] < 200 else 0))
k.Eyes.look = lk
_st = a.Character.step_to

def st(self, x, y, *more):
    r = _st(self, x, y, *more)
    print(f'   [{time.time() - t0:.0f}s] step to {x:.0f},{y:.0f} {r}', flush=True)
    return r
a.Character.step_to = st
_rp = a.Character.run_plan

def rp(self):
    print(f"   [{time.time() - t0:.0f}s] doing {[m['do'] for m in a.orders.plan or []]}", flush=True)
    try:
        _rp(self)
    finally:
        print(f'   [{time.time() - t0:.0f}s] ended at out {T[0] + 45:.0f} right {T[1]:.0f} heading {math.degrees(T[2]) % 360:.0f}, blocks {[[round(v) for v in b[:2]] for b in BL]} gap {bgap[0]:.0f}, wish {a.orders.wish}', flush=True)
a.Character.run_plan = rp
_tell = a.Character.tell

def tell(self, text, face='Happiness'):
    _tell(self, text, face)
    print('      status:', self.status(), flush=True)
a.Character.tell = tell

brain = (li.Ears(wake, audio, li.mic_blocks(audio)), wh, 'claude', deque(maxlen=4), deque())  # nothing here asks the real Claude: see li.ask_claude above


def finish(home, more="") -> None:
    if ASKED.profile:
        print(cozmo_profile.report(), flush=True)
    changed = [p.name for p, when in real_files().items() if REAL.get(p) != when]
    if changed:
        print("REAL FILES CHANGED while this ran:", ", ".join(changed), flush=True)
    print(f"RESULT home {home}; docked {docked[0]}; {time.time() - t0:.0f}s{more}; nearest to the front edge {m['front']:.0f} mm, right edge {m['right']:.0f}, monitor {m['mon']:.0f}, a block he held {m.get('held', 999):.0f}", flush=True)
    os._exit(0)


def outing(minutes: float):
    return a.roam(cli, brain, None, minutes, False)


def stack():
    a.orders.where = "home"
    print("home says:", a.orders.take({"moves": json.loads(ASKED.moves), "say": "Right."}), flush=True)
    return outing(1)


def corner():
    """Shut in at out 36, right -15, behind two blocks he knows about."""
    stock = a.Character.take_stock

    def placed(self):
        stock(self)
        T[:] = [316.0, -147.0, math.radians(162)]
        self.desk.where()
        self.desk.x, self.desk.y, self.desk.heading = T
        for x, y, way, number in BL:
            self.known[number] = (bp.Block(x - 22 * math.cos(way), y - 22 * math.sin(way), way, number), time.monotonic())
        self.share()
        a.orders.wish = "home"
        print("PLACED in the corner and told to go home", flush=True)

    a.Character.take_stock = placed
    return outing(min(ASKED.minutes, 3))


def looks():
    """Read the logo from known spots off to one side, his own idea of where he is being a little wrong."""
    desk = k.Desk(cli, None, False)
    desk.walls, desk.home_x = k.OPEN_WALLS, k.LOGO_BEHIND + k.REAR
    cli.enable_camera()
    wrong, end = [], time.time() + ASKED.minutes * 60
    while time.time() < end:
        x, y = rnd.uniform(135, 180), rnd.choice((-1, 1)) * rnd.uniform(0, 58)
        T[:] = [x, y, math.atan2(-y, -(x + desk.home_x)) + math.radians(rnd.uniform(-3, 3))]
        desk.where()
        desk.x, desk.y, desk.heading, desk.doubt = x + rnd.gauss(0, 5), y + rnd.gauss(0, 7), k.wrap(T[2] + math.radians(rnd.gauss(0, 2))), None
        try:
            desk.look()
        except StopRun as e:
            print("  stopped:", e, flush=True)
        wrong.append(math.dist(desk.where()[:2], T[:2]))
    wrong.sort()
    print(f"{len(wrong)} looks: he is {wrong[len(wrong) // 2]:.0f} mm out in the middle case, {wrong[int(len(wrong) * 0.9)]:.0f} in nine of ten, {wrong[-1]:.0f} at worst", flush=True)
    return None


def rescue():
    out, right, facing = ASKED.at
    docked[0] = False
    T[:] = [out * 10 - 45, right * 10, math.radians(facing)]
    a.orders.stuck = (ASKED.why, tuple(v + w_ for v, w_ in zip(ASKED.at, ASKED.wrong)), None)
    a.outing = lambda brain, args, feed: a.roam(cli, brain, feed, 5, False, args.at, args.holding, args.sure, (), args.unsure, True)
    a.Character.nudge = OPT.get("nudge", 0.0)  # as with --nudge
    return a.rescue(brain, argparse.Namespace(at=None, holding=None, sure=False, may_fall=()), None)


def day():
    """The real loop of --all-day, with a battery that drains and charges fast and a lamp that goes on and off."""
    lamp = [(float(when), state == "on") for when, state in (part.split(":") for part in ASKED.lamp.split(","))]
    minute = lambda: (time.time() - t0) / 60
    lit = lambda: [on for when, on in lamp if when <= minute()][-1]
    a.EARLIEST, a.LOOK_EVERY_S, a.DARK_S, a.FULL_V, a.LEAST_S, a.GO_HOME_BELOW = 0, 3, 12, 4.5, 5, a.HOME_EARLY
    free = [False]

    class Lamp:
        def __init__(self, cli):
            pass

        def look(self, seconds: float = 3.0):
            time.sleep(0.5)
            return (120, 200) if lit() else (6, 11)

    class Night:
        def __init__(self, cli, say=print):
            self.open, was = True, [False]

            def watch() -> None:
                while self.open:
                    time.sleep(0.3)
                    if lit() == was[0]:
                        was[0] = not lit()
                        k.body["dark"] = was[0] and time.monotonic()
                        print(f"   [{minute():.1f} min] the room is {'dark' if was[0] else 'light'}", flush=True)

            threading.Thread(target=watch, daemon=True).start()

        def close(self) -> None:
            self.open = k.body["dark"] = False

    def power() -> None:
        while True:
            time.sleep(0.25)
            VB[0] = min(4.68, VB[0] + 0.0125) if docked[0] else max(3.3, VB[0] - ASKED.drain)

    def phone() -> None:
        for part in ASKED.phone.split(","):
            when, state = part.split(":")
            while minute() < float(when):
                time.sleep(0.2)
            li.jarvis_home.power(state == "on")
            print(f"   [{minute():.1f} min] THE PHONE {'IS ON' if state == 'on' else 'CAME OFF'} ITS CHARGER", flush=True)

    def slip() -> None:
        while minute() < ASKED.slip_at or docked[0]:
            time.sleep(0.2)
        T[0], T[1], T[2] = T[0] + ASKED.slip[0], T[1] + ASKED.slip[1], T[2] + math.radians(ASKED.slip[2])
        print(f"   [{minute():.1f} min] SLIPPED: really at out {(T[0] + 45) / 10:.0f} right {T[1] / 10:.0f}", flush=True)

    def end() -> None:
        time.sleep(ASKED.minutes * 60)
        a.STOP_FILE.touch()

    @contextlib.contextmanager
    def robot(allow_wheels: bool = False):
        free[0] = allow_wheels
        print(f"   [{minute():.1f} min] connected, wheels {'free' if allow_wheels else 'locked'}, {VB[0]:.2f} V", flush=True)
        try:
            yield cli
        finally:
            w[:] = [0.0, 0.0]
            free[0] = False

    send_on = cli.conn.send

    def watched(p) -> None:
        if isinstance(p, pe.DriveWheels) and not free[0] and (p.lwheel_speed_mmps or p.rwheel_speed_mmps):
            print("   WHEELS MOVED WHILE LOCKED", flush=True)
        send_on(p)

    cli.conn.send = watched
    a.Light, a.NightEyes, a.robot, a.on_cozmo_network = Lamp, Night, robot, lambda: True
    a.on_charger = k.on_charger = lambda c: docked[0]
    a.talking_lock = lambda wait=0: contextlib.nullcontext()
    VB[0], a.orders.where = 4.55, "home"
    for job in (power, end, *((slip,) if ASKED.slip_at else ()), *((phone,) if ASKED.phone else ())):
        threading.Thread(target=job, daemon=True).start()
    args = argparse.Namespace(minutes=20, quiet=False, at=None, holding=None, sure=False, may_fall=(3,), all_day=True, stay_in=False)
    outings = parked = 0
    home = True
    while a.at_home(brain, home, True, False):
        a.note("out")
        home = a.outing(brain, args, None) or a.rescue(brain, args, None)
        outings, parked = outings + 1, parked + bool(home and docked[0])
        print(f"   [{minute():.1f} min] OUTING {outings} over: home {home}, docked {docked[0]}, {VB[0]:.2f} V", flush=True)
        args.at = args.holding = None
    return f"{parked} of {outings} outings"


if ASKED.profile:
    import cozmo_profile
    cozmo_profile.start()
threading.Thread(target=app_orders, daemon=True).start()
try:
    came_home = {"outing": lambda: outing(ASKED.minutes), "stack": stack, "day": day, "rescue": rescue, "corner": corner, "looks": looks}[ASKED.mode]()
except BaseException:
    import traceback
    traceback.print_exc(file=sys.stdout)
    came_home = "CRASH"
finish(came_home, f"; little moves {len(gest)}" if gest else "")
