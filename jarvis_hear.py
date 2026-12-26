"""Turning what the mic hears into words, and knowing when somebody has finished talking or is talking over him.

The owner asked: "it should be really natural talking to him". Everything runs on this PC and no sound is ever saved.
Whisper large-v3-turbo on the graphics card does the words, or the small one on the processor if the card is missing or full.
"""

import difflib
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.vad import VadOptions, get_speech_timestamps

RATE, BLOCK = 16000, 1280  # as cozmo_listen.py has them: 80 ms a block
MODELS = Path(__file__).resolve().parent / "models" / "whisper"
HINT = "Jarvis, what time is it?"  # with it he finds his name 100% of the time in noise, not 77%. Keep it this short: with one that had "go to your charger"
# in it, plain buzzing came out as that order
QUICK_S = 0.45  # quiet for this long, he starts working out the words
DONE_S, UNSURE_S = 0.65, 2.3  # quiet for this long ends a whole sentence, or one that sounds unfinished
LONGEST_S = 25.0
# A sentence that ends like this isn't finished
OPEN_END = re.compile(r"(?:\b(?:and|or|but|so|because|if|when|while|than|then|for|to|the|a|an|of|with|without|my|your|his|her|their|our|in|on|at|by|from|into|about|like|is|are|"
                      r"was|were|i|i'm|it's|he's|she's|we|they|you|um+|uh+|er+|hmm*|well|just|can you|could you|would you|will you|show me|tell me|remind me|let me|what's|"
                      r"remind me too|what|who|how|which|where|set|add|text|email|message|ask|say)|,|\.\.\.|\u2026|-|:)\W*$", re.IGNORECASE)
WHOLE = re.compile(r"\W*(so|then|what|who|how|which|where|when|why|like that|say that|you|well|just that)\W*$", re.IGNORECASE)  # but these are whole by themselves


def use_card() -> None:
    """Windows has to be told where pip put NVIDIA's libraries."""
    for folder in Path(sys.prefix, "Lib", "site-packages", "nvidia").glob("*/bin"):
        os.add_dll_directory(str(folder))
        os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ['PATH']}"


class Words:
    """Whisper. transcribe() may be called from several threads, but works on one thing at a time."""

    began = 0.0  # how long after he began to listen the last speech started, in seconds

    def __init__(self, card: bool = True):
        self.lock, self.quick = threading.Lock(), False
        if card and not os.environ.get("JARVIS_NO_CARD"):  # the pretend robot sets that: six at once wouldn't fit on it
            try:
                use_card()
                self.model = WhisperModel("turbo", device="cuda", compute_type="int8_float32", download_root=str(MODELS), local_files_only=True)
                self.text(np.zeros(RATE, np.float32))  # the first go loads everything, and shows whether the card really works
                self.quick = True
                return
            except (RuntimeError, OSError, ValueError) as e:
                print(f"No graphics card for hearing, so he uses the smaller model: {str(e)[:150]}", flush=True)
        self.model = WhisperModel("base.en", device="cpu", compute_type="int8", download_root=str(MODELS), local_files_only=True)

    def segments(self, samples, hot: bool = True) -> list:
        if samples.dtype != np.float32:
            samples = samples.astype(np.float32) / 32768
        with self.lock:
            return list(self.model.transcribe(samples, language="en", beam_size=2 if self.quick else 1, vad_filter=True, without_timestamps=True,
                                              condition_on_previous_text=False, initial_prompt=HINT if hot else None)[0])

    def text(self, samples, hot: bool = True) -> str:
        """hot=False leaves out the hint, for a yes or no and while he talks himself."""
        return " ".join(s.text.strip() for s in self.segments(samples, hot) if s.no_speech_prob < 0.8 or s.avg_logprob > -0.6).strip()


def finished(text: str) -> bool:
    """Whether this sounds like a whole sentence, so he needn't wait to see if there's more."""
    return bool(re.search(r"\w", text)) and (bool(WHOLE.fullmatch(text)) or text.rstrip().endswith("?") or not OPEN_END.search(text))


def listen_out(next_block, words: Words, patience: float, lead=(), only_name=lambda text: False, meter=None, hot: bool = True) -> tuple[str, float] | None:
    """What somebody says, once they have finished, and how loud it was. None if nobody spoke for this long.

    He works out the words as soon as there's a short pause. A whole sentence is answered at once. After one that isn't ("set a timer for..."),
    or his name alone, he waits for the rest. lead: blocks heard just before, to go first. meter(level) is called for every block."""
    options = VadOptions(min_silence_duration_ms=250, speech_pad_ms=60, min_speech_duration_ms=120)
    taken, waited, heard, job = list(lead), 0.0, "", None  # job: (what's being worked out, where the speech in it ended)
    known_end, until, before = 0.0, patience, len(taken) * BLOCK / RATE
    with ThreadPoolExecutor(1) as pool:
        while True:
            block = next_block()
            taken.append(block)
            if meter:
                meter(float(np.sqrt(np.mean(block.astype(np.float32) ** 2))))
            waited += BLOCK / RATE
            if len(taken) % 2 and waited < LONGEST_S:
                continue
            samples = np.concatenate(taken).astype(np.float32) / 32768
            speech = get_speech_timestamps(samples, options)
            length = len(samples) / RATE
            if not speech:
                if waited >= until:
                    return None
                continue
            words.began = speech[0]["start"] / RATE - before
            end = speech[-1]["end"] / RATE
            quiet = length - end
            if quiet >= QUICK_S and end > known_end + 0.1 and (job is None or end > job[1] + 0.1):
                job = pool.submit(words.text, samples, hot), end
            if job and job[1] >= end - 0.1 and (job[0].done() or quiet >= DONE_S):
                heard, known_end = job[0].result(), job[1]
                job = None
            if waited >= LONGEST_S:
                return (heard or words.text(samples, hot)), level(samples, speech)
            if known_end < end - 0.1:
                continue  # still talking, or not worked out yet
            if not re.search(r"\w", heard):
                if quiet >= until:
                    return None
            elif only_name(heard):
                if quiet >= max(until, 2.5):
                    return heard, level(samples, speech)
            elif quiet >= (DONE_S if finished(heard) else UNSURE_S):
                return heard, level(samples, speech)


def carry_on(waiting, words: Words, enough) -> str:
    """What somebody adds to a question after he took it to be finished, or "". waiting() gives the blocks the mic has caught so far, and enough()
    says when to stop looking."""
    options, taken = VadOptions(min_silence_duration_ms=250, speech_pad_ms=60, min_speech_duration_ms=250), []
    while not enough():
        time.sleep(0.12)
        new = waiting()
        if not new:
            continue
        taken += new
        speech = get_speech_timestamps(np.concatenate(taken).astype(np.float32) / 32768, options)
        if not speech:
            taken = taken[-12:]
            continue
        held = []

        def next_block():
            while not held:
                held.extend(waiting())
                if not held:
                    time.sleep(0.02)
            return held.pop(0)
        got = listen_out(next_block, words, 1.0, taken)
        return got[0] if got else ""
    return ""


def level(samples, speech) -> float:
    said = np.concatenate([samples[s["start"]:s["end"]] for s in speech])
    return float(np.sqrt(np.mean(said ** 2))) * 32768 if len(said) else 0.0


def plain(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower().replace("\u2019", "'"))


HUSH = re.compile(r"\W*(?:(?:jarvis|stop|wait|no|nope|okay|ok|hang on|hold on|quiet|shush|sh+|enough|sorry|never ?mind|cancel|shut up|that's (?:it|enough|fine|grand|all)|"
                  r"all ?right|i know|(?:be )?quiet|stop talking|please|yeah|thanks|thank you)\W*)+", re.IGNORECASE)


def just_hush(text: str) -> bool:
    """Said over him, this only means he should stop talking."""
    return bool(HUSH.fullmatch(text))


def without_his(heard: str, his: str) -> str:
    """What was said over him: from the first words that aren't his own."""
    words = list(re.finditer(r"[A-Za-z0-9'\u2019]+", heard))
    mine = not_his(heard, his)
    if not mine:
        return ""
    for i in range(len(words)):
        if plain(words[i].group()) == mine[:1]:
            return heard[words[i].start():].strip()
    return heard


class Echo:
    """Tells somebody talking over him from his own voice coming back through the mic, by comparing what he was sent with what the mic hears.
    Measured on him: his voice alone reaches at most 0.03 on this scale, and somebody half as loud as him at least 0.14."""

    EDGES = [200, 400, 700, 1000, 1400, 1900, 2500, 3200, 4200, 5500, 7000]  # Hz
    ROOM = [-6.25, -5.12, -4.34, -3.45, -2.48, -3.14, -3.05, -2.83, -2.07, -1.84]  # how much of each band of his sound reaches the mic, as powers of ten, measured on his charger
    HOP = 160  # 10 ms
    LEAST = 1e5  # in each band: quieter than this is the room, not somebody talking to him
    SUSPECT, PLAIN = 0.12, 0.35
    scale = 0.0  # louder or quieter than when that was measured, as he moves and his volume changes. Kept from one answer to the next

    def __init__(self):
        self.lag, self.match, self.steady = None, 0.0, 0

    @classmethod
    def bands(cls, x: np.ndarray) -> np.ndarray:
        frames = np.lib.stride_tricks.sliding_window_view(x, 512)[::cls.HOP] * np.hanning(512).astype(np.float32)
        power, f = np.abs(np.fft.rfft(frames, axis=1)) ** 2, np.fft.rfftfreq(512, 1 / RATE)
        return np.stack([power[:, (f >= a) & (f < b)].sum(1) for a, b in zip(cls.EDGES, cls.EDGES[1:])])

    def look(self, mic: np.ndarray, sent: np.ndarray, quiet: np.ndarray) -> tuple[float, float, int]:
        """mic and sent: the same stretch of time, 16000 a second. quiet: the room's own bands. Returns how much more there is than he'd make, over
        the last half second and the last 0.8 s, and where that began (in samples)."""
        heard, made = self.bands(mic), self.bands(sent)
        quiet = np.maximum(3 * quiet, self.LEAST)
        n = heard.shape[1]
        if n < 120 or made[3:8].max() < 1e6:
            return 0.0, 0.0, 0
        a, b = np.log10(heard[3:8] + 1).mean(0), np.log10(made[3:8] + 1).mean(0)
        with np.errstate(invalid="ignore", divide="ignore"):  # while nothing is sent yet
            fits = [(float(np.nan_to_num(np.corrcoef(a[lag:], b[:n - lag])[0, 1])), lag) for lag in range(5, min(60, n - 80))]
        best = max(fits, default=(0.0, 0))
        self.steady = self.steady + 1 if self.lag is not None and abs(best[1] - self.lag) <= 2 else 0
        self.match, self.lag = best
        if self.match < 0.5 or self.steady < 2:  # until the delay is known, anything looks like somebody else
            return 0.0, 0.0, 0
        made = np.concatenate([np.zeros((len(made), self.lag)), made[:, :n - self.lag]], 1) * (10.0 ** np.array(self.ROOM))[:, None]
        over, tail, scale = np.zeros(n), np.zeros(len(made)), Echo.scale
        for k in range(n):
            tail = np.maximum(made[:, k], tail * 0.8)
            more = np.log10((heard[:, k] + 1) / (tail * 10 ** scale + quiet + 1))
            over[k] = np.clip(more[1:8], -0.3, 1.2).mean()
            if (made[1:8, k] * 10 ** scale > 10 * quiet[1:8]).sum() >= 4:  # he's plainly talking, so learn how loud that is here, slowly
                scale += float(np.clip((np.median(more[1:8]) + 0.2) * 0.01, -0.001, 0.001))
        Echo.scale = min(1.0, max(-1.5, Echo.scale + 0.2 * (scale - Echo.scale)))
        short, long = float(over[-50:].mean()), float(over[-80:].mean())
        began = n - 1
        while began > 0 and over[max(0, began - 25):began].mean() > 0.15:
            began -= 1
        return short, long, began * self.HOP


class Over:
    """Listens for somebody talking over him, while he talks. sent: (when, sound) of all he was sent lately. duck(True) makes him quieter meanwhile."""

    NODS = {"mm", "mmm", "hmm", "mhm", "hm", "uh", "huh", "um", "ah", "oh", "aha"}  # only shows somebody is following: "Mm-hmm" lost him a calendar event
    STOPPERS = {"stop", "wait", "jarvis", "quiet", "shush", "enough", "hang", "hold", "cancel"}

    def __init__(self, words: Words, his: str, sent, duck=lambda on: None):
        self.words, self.his, self.sent, self.duck = words, his, sent, duck
        self.mic, self.found, self.lead, self.was = [], "", [], set()  # mic: (when, block), filled by Ears
        self.looks = 0  # how many in a row have shown somebody
        self.echo, self.done, self.quiet = Echo(), threading.Event(), None
        self.thread = threading.Thread(target=self.run, daemon=True)
        if words.quick:
            self.thread.start()

    def lined_up(self) -> tuple[np.ndarray, np.ndarray, list]:
        """The last 8 s of the mic, and what he was sent over the same time."""
        mic = list(self.mic)
        start = min(t - (i + 1) * BLOCK / RATE for i, (t, _) in enumerate(mic))  # blocks come steadily but are fetched late, some more than others
        skip = max(0, len(mic) - 100)
        blocks = [b for _, b in mic[skip:]]
        start += skip * BLOCK / RATE
        heard = np.concatenate(blocks).astype(np.float32)
        made = np.zeros(len(heard), np.float32)
        runs, end = [], 0.0  # 30 pieces a second, sent a little unevenly but played evenly
        for t, sound in list(self.sent):
            if t < start - 1:
                continue
            if not runs or t - end > 0.25:
                runs.append((t, []))
                end = t
            runs[-1][1].append(sound)
            end += 1 / 30
        for t, sounds in runs:
            sound = np.concatenate(sounds)
            size = int(len(sounds) * RATE / 30)
            sound = np.interp(np.arange(size) * len(sound) / size, np.arange(len(sound)), sound)
            i = int((t - start) * RATE)
            if i >= len(made):
                continue
            sound, i = sound[max(0, -i):], max(0, i)
            sound = sound[:len(made) - i]
            made[i:i + len(sound)] = sound
        return heard, made, blocks

    def run(self) -> None:
        try:
            while not self.done.wait(0.2):
                if len(self.mic) < 18:
                    continue
                heard, made, blocks = self.lined_up()
                if self.quiet is None:
                    self.quiet = np.median(Echo.bands(heard[:RATE // 4]), axis=1)  # before his first word comes out
                short, long, began = self.echo.look(heard, made, self.quiet)
                suspect = short > Echo.SUSPECT
                self.duck(suspect)
                if self.judge(heard, blocks, long, began, suspect):
                    return
        except Exception as e:  # without it only his name stops him, as before
            print(f"(listening while talking: {e})", flush=True)

    def judge(self, heard, blocks, long: float, began: int, suspect: bool) -> bool:
        """Whether that's somebody talking to him, by the words."""
        self.looks = self.looks + 1 if suspect else 0
        if self.looks < 2 and (suspect or len(self.mic) % 4):  # one bang or cough isn't somebody talking
            return False
        got = [s for s in self.words.segments(heard[-int(2.4 * RATE):] / 32768, hot=False) if s.no_speech_prob < 0.6 and s.avg_logprob > -1.0]
        text, sure = " ".join(s.text.strip() for s in got), max((s.avg_logprob for s in got), default=-9.0)
        left = [w for w in not_his(text, self.his) if w not in self.NODS]
        stops = set(left) & self.STOPPERS
        if suspect and (len(left) >= 2 or left and long > Echo.PLAIN) or stops and (stops & self.was or sure > -0.45):
            self.found = text
            first = max(0, began // BLOCK - 4) if suspect else len(blocks) - 25
            self.lead = blocks[max(0, first):]
            return True
        self.was = stops
        return False

    def stop(self) -> None:
        self.done.set()
        self.duck(False)


def not_his(heard: str, his: str) -> list[str]:
    """The words in what the mic heard that aren't his own coming back. Whisper mishears a few of his too, so one odd word among his doesn't count."""
    mic, own = plain(heard), plain(his)
    if not own:
        return mic
    left, at = [], 0
    joined = "".join(own)
    for tag, a, b, _, _ in difflib.SequenceMatcher(None, mic, own, autojunk=False).get_opcodes():
        if tag != "equal":
            run = mic[a:b]
            text = "".join(run)
            near = difflib.SequenceMatcher(None, text, joined, autojunk=False).find_longest_match().size
            if near < 0.7 * len(text):
                left += run
    return left
