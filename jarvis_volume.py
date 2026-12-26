"""How loud he is, by voice: "louder", "speak up", "a bit quieter", "turn it down", "volume 4", "full volume", "what's your volume?".

Part of cozmo_listen.py. Fixed rules on what the mic heard, no Claude. One level for the day and a quieter one for the night, 1 to 10, kept in
volume.json. "Be quiet" is something else: jarvis_rest.py.
Run it alone to try the phrases:  .venv\\Scripts\\python.exe jarvis_volume.py
"""

import json
import re
from pathlib import Path

from jarvis_extras import number
from jarvis_rest import tidy

SAVED = Path(__file__).resolve().parent / "volume.json"
STEP = 6500  # of his 65535
USUAL = {"day": 7, "night": 3}
SOUNDS = 0.67  # his beeps, next to his voice
HOW = r"(?P<how>(just )?(a (little |tiny )?(bit|little|touch|tad)|a lot|much|way|even) )?"
LOUDER = (rf"(talk |speak |be |go |get )?(up )?{HOW}(louder|more loudly)|(speak|talk) up( a (little |tiny )?(bit|little|lot))?|(turn|crank) (it|yourself|your (volume|voice)|the (volume|sound)) up( a (bit|little|lot))?"
          r"|turn up (your|the) (volume|voice|sound)|(volume|sound) up|(raise|increase) (your|the) (volume|voice)|(i )?(can't|cannot|can hardly|can barely) hear you|you're (too|very|so) quiet")
QUIETER = (rf"(talk |speak |be |go |get )?{HOW}(quieter|softer|more quietly|less loud(ly)?)|(turn|bring) (it|yourself|your (volume|voice)|the (volume|sound)) down( a (bit|little|lot))?"
           r"|turn down (your|the) (volume|voice|sound)|(volume|sound) down|(lower|reduce|decrease) (your|the) (volume|voice)|keep your voice down|not so loud|((you're|that's|that was) )?(too|very|so|way too) loud")
SET = r"((set|put|turn|change) )?((your|the) )?(volumes?|sound)( level)?( up| down)?( to| at)? (?P<level>[a-z0-9]+)(?P<percent> ?(percent|per cent))?( out of (10|ten))?"
MOST = r"(go )?((full|max|maximum) (volume|blast)|as loud as (you can|possible))"
LEAST = r"((lowest|minimum|min) volume|as quiet(ly)? as (you can|possible)|whisper)"
ASK = r"(what's|what is|how loud is|how loud's) (your|the) (volume|voice)( (at|on|set to))?|how loud are you|(what|which) volume are you( on| at| set to)*"


class Volume:
    def __init__(self, path: Path | None = SAVED):
        self.path, self.levels = path, dict(USUAL)
        try:
            saved = json.loads(path.read_text(encoding="utf-8")) if path else {}
            self.levels.update({k: max(1, min(10, int(saved[k]))) for k in USUAL if k in saved})
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def speech(self, night: bool = False) -> int:
        return min(65535, STEP * self.levels["night" if night else "day"])

    def sounds(self, night: bool = False) -> int:
        return round(SOUNDS * self.speech(night))

    def put(self, level: int, night: bool) -> int:
        when = "night" if night else "day"
        self.levels[when] = max(1, min(10, level))
        if self.path:
            try:
                self.path.write_text(json.dumps(self.levels), encoding="utf-8")
            except OSError as e:
                print(f"(couldn't keep the volume: {e})", flush=True)
        return self.levels[when]

    def hear(self, heard: str, night: bool = False) -> str | None:
        """What to say, in the new volume, or None if he meant something else."""
        text = re.sub(r"\byou are\b", "you're", tidy(heard)[0])
        was = self.levels["night" if night else "day"]
        for pattern, way in ((LOUDER, 1), (QUIETER, -1)):
            if m := re.fullmatch(pattern, text):
                size = 1 if re.search(r"\b(bit|little|touch|tad)\b", text) else 3 if re.search(r"\b(lot|much|way)\b", text) else 2
                now = self.put(was + way * size, night)
                if now == was:
                    return "This is as loud as I go." if way > 0 else "This is as quiet as I go."
                return f"How's this? Volume {now}."
        if re.fullmatch(MOST, text):
            self.put(10, night)
            return "Full volume. You asked for it."
        if re.fullmatch(LEAST, text):
            self.put(1, night)
            return "Okay. Barely a whisper."
        if re.fullmatch(ASK, text):
            return f"I'm at {was} out of 10."
        if m := re.fullmatch(SET, text):
            level = number(m["level"])
            if level is None:
                return None
            if m["percent"] or level > 10:
                level = level / 10
            if not 0 <= level <= 10:
                return "Pick a number from 1 to 10."
            return f"Volume {self.put(round(level), night)}."
        return None


if __name__ == "__main__":
    for phrase in ("Louder", "Talk a bit louder please", "Can you speak up?", "turn it up", "Turn yourself down a bit.", "much quieter", "volume 4", "Set your volume to eight",
                   "volume to 50 percent", "full volume", "what's your volume?", "I can't hear you", "You're too loud", "You are too loud, Jarvis", "volume twenty", "whisper", "speak up a bit",
                   "be quiet", "turn up at 5", "who's louder, a lion or a tiger", "what's the volume of a sphere", "turn it down", "stay quiet", "volume of a cube", "turn around", "sound good"):
        v = Volume(None)
        print(f"{phrase!r:40} {v.hear(phrase)!s:42} day {v.levels['day']}")
