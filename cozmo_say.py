"""Make Cozmo say something, with small head movements. Desk-safe: no wheels, no lift.

Run:  .venv\\Scripts\\python.exe cozmo_say.py "Hello there"
      add --wav-only out.wav to create the speech without contacting Cozmo

Speech is made on this PC by Piper, or by Windows' built-in voice if Piper isn't there. Nothing is sent online.
Exit codes: 0 spoken, 1 failed, 2 not on Cozmo's Wi-Fi, 3 busy with another script.
"""

import argparse
import io
import math
import os
import re
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time
import wave
from collections import deque
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
import pycozmo
from pycozmo.robot import RobotStatusFlag

from cozmo_test import on_cozmo_network

VOLUME = 45000  # 0-65535
PITCH = "+25%"
RATE = "+5%"
WAKE_S = 1.0  # he loses up to 0.7 s from the start of a sound (cozmo_sound_test.py), so a faint hiss goes first
HISS = 120  # out of 32767, also under the pauses between sentences
MAX_CHARS = 1200  # roughly 80 seconds of speech
LOCK_PORT = 47551  # held on localhost while talking, so two scripts can't overlap

# The text arrives as SSML in a file, never as part of the command.
PS_SPEAK = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(22050, 'Sixteen', 'Mono')
$s.SetOutputToWaveFile($env:COZMO_WAV, $f)
$s.SpeakSsml([IO.File]::ReadAllText($env:COZMO_SSML))
$s.Dispose()
"""


VOICE = Path(__file__).resolve().parent / "models" / "voice" / "en_GB-alan-medium.onnx"


@cache
def natural_voice():
    """The Piper voice, loaded once, or None if it can't be used."""
    if not VOICE.exists():
        return None
    try:
        from piper import PiperVoice
        return PiperVoice.load(VOICE)
    except Exception as e:  # any trouble here must not leave him mute
        print(f"Using the Windows voice, because the better one didn't load: {e}", flush=True)
        return None


def lively_speech(clean: str, wav: Path) -> bool:
    """Speech from the Kokoro voice picked with cozmo_voice.py --use. False if none is, or it didn't work, so Piper does it."""
    try:
        import cozmo_voice
        pick = cozmo_voice.chosen()
        if not pick:
            return False
        pcm = cozmo_voice.say(clean, pick["voice"], float(pick.get("speed", 1.0)))
        if not len(pcm):
            return False
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(cozmo_voice.COZMO_RATE)
            w.writeframes((pcm / max(1e-6, np.abs(pcm).max()) * 29000).astype("<i2").tobytes())
        return True
    except Exception as e:  # any trouble here must not leave him mute
        print(f"Using his old voice, because the new one didn't work: {e}", flush=True)
        return False


def windows_speech(clean: str, wav: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        ssml = Path(tmp) / "speech.xml"
        ssml.write_text(
            '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-GB">'
            f'<prosody pitch="{PITCH}" rate="{RATE}">{escape(clean)}</prosody></speak>',
            encoding="utf-8")
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", PS_SPEAK],
            env={**os.environ, "COZMO_WAV": str(wav.resolve()), "COZMO_SSML": str(ssml)},
            check=True, capture_output=True, text=True, timeout=60)


def make_speech(text: str, wav: Path, lively: bool = True) -> float:
    """Write text as speech to wav, evened out to a good level. Returns its length in seconds."""
    clean = "".join(c if c.isprintable() else " " for c in text)
    clean = re.sub(r"(?<=[.!?])(\s*\.)+(?=\s|$)", "", clean)  # a dot left over after "9 a.m.." was spoken as "dot" at the start of the next thing he said
    if not (lively and lively_speech(clean, wav)):
        voice = natural_voice()
        if voice:
            with wave.open(str(wav), "wb") as w:
                voice.synthesize_wav(clean, w)
        else:
            windows_speech(clean, wav)
    with wave.open(str(wav), "rb") as w:
        params = w.getparams()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(float)
    peak = np.abs(pcm).max() if len(pcm) else 0
    if not peak:
        raise RuntimeError("The voice produced silent speech.")
    first = int(np.argmax(np.abs(pcm) > peak * 0.02))
    pcm = pcm[max(0, first - params.framerate // 20):]  # the voice's own silence at the start
    pcm = np.concatenate([np.zeros(int(params.framerate * WAKE_S)), pcm * (29000 / peak)])
    pcm += np.random.default_rng().uniform(-HISS, HISS, len(pcm))
    with wave.open(str(wav), "wb") as w:
        w.setparams(params)
        w.writeframes(pcm.astype("<i2").tobytes())
    return len(pcm) / params.framerate


REFRESH_S = 5.0  # he blanks a picture by himself after 30 s


def lean_pictures(cli) -> None:
    """Send each picture once, and again every few seconds. pycozmo sends the last one 30 times a second, beside his sound. A picture of some words
    is 300 to 900 bytes, which doesn't fit in one packet with the sound, and answers shown on his face weren't heard (the owner)."""
    controller = cli.anim_controller
    send, sent = cli.conn.send, [None, 0.0]
    cli.sent_sound = deque(maxlen=400)  # (when, sound) of the last 13 s of speech

    class Conn:
        def __getattr__(self, name):
            return getattr(cli.conn, name)

        def send(self, pkt) -> None:
            if (sound := getattr(pkt, "sound", None)) is not None:
                cli.sent_sound.append((time.monotonic(), sound))
            elif isinstance(pkt, pycozmo.protocol_encoder.DisplayImage):
                now, image = time.monotonic(), bytes(pkt.image)
                if image == sent[0] and now - sent[1] < REFRESH_S:
                    return
                sent[:] = image, now
            send(pkt)

    class Cli:
        conn = Conn()

        def __getattr__(self, name):
            return getattr(cli, name)

    controller.cli = Cli()


@contextmanager
def robot(allow_wheels: bool = False):
    """Connect to Cozmo. Raises PyCozmoException if he doesn't answer.

    Any wheel movement is stopped unless allow_wheels is set. Only cozmo_explore.py may set it.
    """
    if os.environ.get("JARVIS_FIXING"):  # a repair session working on the code by itself (jarvis_fix.py)
        raise pycozmo.exception.PyCozmoException("a repair session may not connect to him")
    cli = pycozmo.Client()
    cli.wheels_moved, stopped = False, [0.0]

    def watch_wheels(client, *_):
        if client.robot_status & RobotStatusFlag.ARE_WHEELS_MOVING and time.monotonic() - stopped[0] > 1:  # pushed by hand, it comes many times a second
            client.wheels_moved, stopped[0] = True, time.monotonic()
            client.stop_all_motors()

    guard = None
    if allow_wheels:
        from cozmo_guard import Guard
        guard = Guard()  # stops him if this program dies while he is moving
        guard.follow(cli)
    cli.start()
    try:
        cli.connect()
        cli.wait_for_robot()
        if not allow_wheels:
            cli.add_handler(pycozmo.event.EvtRobotStateUpdated, watch_wheels)
        lean_pictures(cli)
        yield cli
    finally:
        if guard:
            cli.stop_all_motors()
            time.sleep(0.1)
        cli.disconnect()
        cli.stop()
        if guard:
            guard.goodbye()


@contextmanager
def talking_lock(wait: float = 0.0):
    """Hold Cozmo so two scripts can't use him at once. Raises OSError if he stays busy."""
    end = time.monotonic() + wait
    while True:
        lock = socket.socket()
        try:
            lock.bind(("127.0.0.1", LOCK_PORT))
            break
        except OSError:
            lock.close()
            if time.monotonic() >= end:
                raise
            time.sleep(0.5)
    try:
        yield
    finally:
        lock.close()


class Talk:
    """Speech from the lively voice, made a sentence at a time while he is already saying the one before. The first is made here, so
    he can start as soon as this returns. Raises if that voice isn't in use or doesn't work, and Piper does it all instead."""

    GAP_S = 0.16  # between sentences

    def __init__(self, text: str):
        import cozmo_voice
        pick = cozmo_voice.chosen()
        if not pick:
            raise LookupError("the lively voice isn't in use")
        clean = "".join(c if c.isprintable() else " " for c in text)
        self.voice, self.rate = cozmo_voice, cozmo_voice.COZMO_RATE
        self.pick, self.lines = pick, cozmo_voice.sounds(clean)
        self.gain, self.made, self.stopped, self.lock = None, False, False, threading.Lock()
        self.first = self.packets(self.lines[0], first=True)

    def packets(self, line: str, first: bool = False) -> list:
        pcm = self.voice.say_sounds(line, self.pick["voice"], float(self.pick.get("speed", 1.0)))
        if not len(pcm):
            if first:
                raise RuntimeError("the lively voice made no sound")
            return []
        if self.gain is None:
            self.gain = 27000 / max(1e-6, np.abs(pcm).max())
        pcm = np.clip(pcm * self.gain, -32000, 32000)
        return self.encode(np.concatenate([np.zeros(int(self.rate * (WAKE_S if first else 0))), pcm, np.zeros(int(self.rate * self.GAP_S))]))

    def encode(self, pcm: np.ndarray) -> list:
        pcm = pcm + np.random.default_rng().uniform(-HISS, HISS, len(pcm))
        held = io.BytesIO()
        with wave.open(held, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(self.rate)
            w.writeframes(pcm.astype("<i2").tobytes())
        held.seek(0)
        packets = pycozmo.audio.load_wav(held)
        size = self.rate // 30
        for i, packet in enumerate(packets):  # so that he can tell his own voice from somebody talking over him
            part = pcm[i * size:(i + 1) * size]
            packet.sound = np.pad(part, (0, size - len(part))).astype(np.float32)
        return packets

    def add(self, cli, packets: list) -> None:
        with self.lock:
            if not self.stopped:
                cli.anim_controller.play_audio(packets)

    def make_rest(self, cli) -> None:
        try:
            for line in self.lines[1:]:
                if self.stopped:
                    return
                self.add(cli, self.packets(line))
        except Exception as e:
            print(f"The rest of that didn't get said: {e}", flush=True)
        finally:
            self.made = True

    def start(self, cli) -> None:
        self.add(cli, self.first)
        threading.Thread(target=self.make_rest, args=(cli,), daemon=True).start()

    def finished(self, cli) -> bool:
        """Everything has gone to him. Meanwhile keeps a faint hiss going if the next sentence is late, or he'd miss the start of it."""
        left = len(cli.anim_controller.queue.audio_queue)
        if self.made:
            return left == 0
        if left < 6:
            self.add(cli, self.encode(np.zeros(self.rate // 5)))
        return False

    def stop(self) -> None:
        with self.lock:
            self.stopped = True


def speak(cli, wav: Path | None, seconds: float, interrupted=lambda: False, talk: Talk | None = None) -> bool:
    """Play speech on a connected Cozmo with small head movements. It comes from wav, or from talk.

    interrupted() is polled while he talks. If it returns True he stops at once. Returns True only if
    he got to the end. Being pushed doesn't end it: it used to, for good, so he listened while the sound was still coming out of him, heard
    himself, and answered that, over and over.
    """
    finished = []
    cut_off = False

    def done(*_):
        finished.append(True)

    if not talk:  # it also comes whenever a sentence is late, so talk keeps its own count
        cli.add_handler(pycozmo.event.EvtAudioCompleted, done)
    cli.set_volume(getattr(cli, "volume", VOLUME))  # cozmo_alive.py turns it down at night
    gaze = getattr(cli, "gaze", 20)  # degrees; cozmo_alive.py raises it to look up at the owner
    still = getattr(cli, "following", False)  # his head is busy following a face
    if not still:
        cli.set_head_angle(math.radians(gaze), max_speed=3.0)
    try:
        if talk:
            talk.start(cli)
        else:
            cli.play_audio(str(wav))
        end = time.monotonic() + seconds + 10
        next_move = 0.0
        while not finished and time.monotonic() < end:
            if talk and talk.finished(cli):
                finished.append(True)
                time.sleep(0.25)  # what he still has in hand
                break
            if interrupted():
                cut_off = True
                if talk:
                    talk.stop()  # first, or the next sentence would follow
                cli.cancel_anim()
                break
            if not still and time.monotonic() >= next_move:
                cli.set_head_angle(math.radians(random.uniform(gaze - 8, gaze + 8)), max_speed=2.0)
                next_move = time.monotonic() + random.uniform(0.4, 0.9)
            time.sleep(0.03)
    finally:
        if talk:
            talk.stop()
        if not finished and not cut_off:
            cli.cancel_anim()  # nothing may still be coming out of him once this returns
        if not talk:
            cli.del_handler(pycozmo.event.EvtAudioCompleted, done)
        if not still:
            cli.set_head_angle(math.radians(10), max_speed=2.0)
        if not cut_off:
            time.sleep(0.5)
    return bool(finished) and not cut_off


def main() -> int:
    parser = argparse.ArgumentParser(description="Make Cozmo say something.")
    parser.add_argument("text")
    parser.add_argument("--wav-only", type=Path, metavar="FILE")
    args = parser.parse_args()
    text = args.text.strip()
    if not text or len(text) > MAX_CHARS:
        print(f"FAIL: text must be 1 to {MAX_CHARS} characters.")
        return 1
    if args.wav_only:
        print(f"Created {make_speech(text, args.wav_only):.1f} s of speech.")
        return 0
    if not on_cozmo_network():
        print("FAIL: this PC is not on Cozmo's Wi-Fi. Nothing was sent.")
        return 2
    try:
        with talking_lock(wait=110), tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "speech.wav"
            seconds = make_speech(text, wav)
            with robot() as cli:
                ok = speak(cli, wav, seconds)
                print(f"Battery: {cli.battery_voltage:.2f} V")
    except OSError:
        print("FAIL: Cozmo is busy with another script.")
        return 3
    except pycozmo.exception.PyCozmoException as e:
        print(f"FAIL: {e}")
        return 1
    print("Spoken." if ok else "FAIL: speech did not finish.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
