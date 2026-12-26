"""Which of this PC's outputs the sound comes out of, headphones or speakers, and how loud each one is (the owner asked).

"Use my headphones", "put the music on the speakers", "turn the speakers down a bit", "headphones to 40 percent", "mute the speakers", "what's the sound
coming out of?". Fixed rules on what the mic heard, no Claude. jarvis_spotify.py uses it to ask "headphones or speakers?" when it can't tell.

It changes the output for the whole PC, as Windows' own sound menu does, so a game's sound moves as well. How loud he himself talks is jarvis_volume.py.
Windows has no published way to change the output. The one used here (IPolicyConfig) is what every such program uses, but an update could break it.
Run it alone to see the outputs. It changes nothing:  .venv\\Scripts\\python.exe jarvis_speaker.py
"""

import ctypes
import re
import uuid
from contextlib import contextmanager
from ctypes import HRESULT, POINTER, byref, c_float, c_int, c_ubyte, c_uint, c_ushort, c_void_p, c_wchar_p
from typing import NamedTuple

from jarvis_extras import number

SPOT = r"(?P<spot>head ?phones?|head ?set|ear ?phones?|ear ?buds|(loud ?)?speakers?|monitor)"
ANY = SPOT[:-1] + r"|computer|pc|laptop|system|windows)"
THE = r"((my|the) )?"  # "your speaker" is his own
SOUND = r"(it|this|that|everything|(the |my |some )?(music|tunes|song|sound|audio|spotify|(audio |sound )?output( device)?|speaker))"
USE = (rf"((switch|change|swap|play)( {SOUND})?|(move|put|set|send|transfer) {SOUND})( over| back)* (to|on|onto|through) {THE}{SPOT}( instead| now)?"  # "go to the speakers" is for his wheels
       rf"|(use|switch|try) {THE}{SPOT}( instead| now| for (the )?(music|sound))?")
WEARING = rf"((i've (got|put)|i have) {THE}{SPOT} (on|in)|(i'm|i am) (wearing|using) {THE}{SPOT})( now)?"
ANSWER = rf"((on|to|use|through|out of|put it on|play it on|it's|just|um|uh) )*{THE}{SPOT}"
SAME = r"(either|any|whatever|whichever|you (pick|choose)|(it )?doesn't matter|i don't (mind|care)|(the )?same( one)?( as (before|now|last time))?|leave it( where it is| as it is)?)( one| of them)?"
STEP = r"( (a (little )?(bit|little|touch)|a lot|way))?"
LOUD = (rf"(turn|put|bring|crank) {THE}{ANY}( volume)? (?P<way>up|down){STEP}|(turn|crank) (?P<way>up|down) {THE}{ANY}( volume)?{STEP}|{THE}{ANY}{STEP} (?P<way>louder|quieter)"
        rf"|((set|put|turn|change) )?{THE}{ANY}( volume)?( up| down)?( to| at)? (?P<level>[a-z0-9]+)( ?(percent|per cent|%))?"
        rf"|((set|put|turn|change) )?(the )?volume (of|on) {THE}{ANY}( up| down)?( to| at)? (?P<level>[a-z0-9]+)( ?(percent|per cent|%))?")
MUTE = rf"(?P<un>un)?mute {THE}{ANY}"
HOW_LOUD = rf"(what's|what is) {THE}{ANY}( volume)?( (at|on|set to))|(what's|what is) {THE}{ANY} volume|how loud (is|are) {THE}{ANY}|(what's|what is) the volume (of|on) {THE}{ANY}"
WHICH = (r"(what|which) (speakers?|output) (is|are|am) (it|that|this|i|we|you|the (music|sound))( playing| coming)?( on| using| from| through| out of)*"
         r"|(what's|what is|which is) the (current |sound |audio )*(speaker|output)( device)?( now)?|(where's|where is) the (sound|music|audio) (coming|playing)( out)?( on| of| from| through)*|(what's|what is) the (sound|music|audio) coming( out)?( of| from| through)+"
         r"|(is (it|the (sound|music))|am i) on (the )?(headphones or (the )?speakers|speakers or (the )?headphones)")
FAINT = 0.0005  # quieter than this and nothing is coming out


class Output(NamedTuple):
    id: str
    name: str  # what Windows calls it, such as "Headphones"
    kind: str  # "headphones", "speakers", "monitor" or "other"
    current: bool
    level: int  # 0 to 100
    muted: bool


class NoSound(Exception):
    """Something that couldn't be done, in words he can say."""


def _guid(text: str):
    return (c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


class _Key(ctypes.Structure):
    _fields_ = [("group", c_ubyte * 16), ("number", c_uint)]


class _Value(ctypes.Structure):
    _fields_ = [("type", c_ushort), ("spare", c_ushort * 3), ("text", c_void_p), ("more", c_void_p)]


ENUMERATOR, IENUMERATOR = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
POLICY, IPOLICY = _guid("870AF99C-171D-4F9E-AF0D-E63DF40C2BC9"), _guid("F8679F50-850A-41CF-9C72-430F290290C8")
IVOLUME, IMETER = _guid("5CDF2C82-841E-4546-9722-0CF74078229A"), _guid("C02216F6-8C67-4B5B-9D00-D008E73E0064")
NAME = _Key(_guid("a45c254e-df1c-4efd-8020-67d146a850e0"), 2)
SHAPE = _Key(_guid("1da5d803-d492-4edd-8c23-e0c0ffee7f0e"), 0)
SHAPES = {1: "speakers", 3: "headphones", 5: "headphones", 9: "monitor"}  # Windows' own idea of it, for when the name doesn't say
ROLES = (0, 1, 2)  # ordinary sound, music, calls


def _call(thing: c_void_p, place: int, *args) -> None:
    """Call one of a Windows object's functions by its place in its table. args: (type, value) pairs."""
    table = ctypes.cast(thing, POINTER(POINTER(c_void_p))).contents
    ctypes.WINFUNCTYPE(HRESULT, c_void_p, *(t for t, _ in args))(table[place])(thing, *(v for _, v in args))


def _get(thing: c_void_p, place: int, *args) -> c_void_p:
    """The same, for one that hands back another object."""
    out = c_void_p()
    _call(thing, place, *args, (c_void_p, byref(out)))
    return out


def _free(thing: c_void_p) -> None:
    table = ctypes.cast(thing, POINTER(POINTER(c_void_p))).contents
    ctypes.WINFUNCTYPE(c_uint, c_void_p)(table[2])(thing)


@contextmanager
def _kept(thing: c_void_p):
    try:
        yield thing
    finally:
        _free(thing)


@contextmanager
def _windows():
    """Windows' list of outputs. Works from any thread."""
    ole = ctypes.windll.ole32
    ours = ole.CoInitializeEx(None, 0) >= 0  # below 0: this thread already has it the other way, which will do
    try:
        yield _made(ENUMERATOR, IENUMERATOR)
    except OSError as e:
        print(f"(sound outputs: {e})", flush=True)
        raise NoSound("Windows wouldn't let me do that.") from None
    finally:
        if ours:
            ole.CoUninitialize()


def _made(what, how) -> c_void_p:
    out = c_void_p()
    ctypes.OleDLL("ole32").CoCreateInstance(byref(what), None, 23, byref(how), byref(out))
    return out


def _text(pointer) -> str:
    try:
        return ctypes.wstring_at(pointer) if pointer else ""
    finally:
        ctypes.windll.ole32.CoTaskMemFree(c_void_p(pointer))


def _id(device: c_void_p) -> str:
    out = c_void_p()
    _call(device, 5, (c_void_p, byref(out)))
    return _text(out.value)


def _default(windows: c_void_p, role: int) -> str:
    try:
        with _kept(_get(windows, 4, (c_int, 0), (c_int, role))) as device:
            return _id(device)
    except OSError:  # nothing is plugged in
        return ""


def _part(device: c_void_p, how) -> c_void_p:
    return _get(device, 3, (c_void_p, byref(how)), (c_uint, 23), (c_void_p, None))


def outputs() -> list[Output]:
    """Every output that is plugged in and switched on."""
    found = []
    with _windows() as windows, _kept(windows):
        now = _default(windows, 1)
        with _kept(_get(windows, 3, (c_int, 0), (c_uint, 1))) as devices:
            count = c_uint()
            _call(devices, 3, (c_void_p, byref(count)))
            for i in range(count.value):
                with _kept(_get(devices, 4, (c_uint, i))) as device, _kept(_get(device, 4, (c_uint, 0))) as about, _kept(_part(device, IVOLUME)) as volume:
                    name, shape, level, muted = _Value(), _Value(), c_float(), c_int()
                    _call(about, 5, (c_void_p, byref(NAME)), (c_void_p, byref(name)))
                    _call(about, 5, (c_void_p, byref(SHAPE)), (c_void_p, byref(shape)))
                    _call(volume, 9, (c_void_p, byref(level)))
                    _call(volume, 15, (c_void_p, byref(muted)))
                    called = _text(name.text) or "Unnamed"
                    found.append(Output(this := _id(device), called, kind(called) or SHAPES.get((shape.text or 0) & 0xFFFFFFFF, "other"), this == now, round(level.value * 100), bool(muted.value)))
    return found


def kind(words: str) -> str:
    """Which sort of output a name or a spoken word means."""
    words = words.lower().replace(" ", "")
    return ("headphones" if re.search(r"head(phone|set)|ear(phone|bud)|airpod", words) else "speakers" if "speaker" in words else "monitor" if words == "monitor" else "")


def _with(output: Output, how, work) -> None:
    with _windows() as windows, _kept(windows), _kept(_get(windows, 5, (c_wchar_p, output.id))) as device, _kept(_part(device, how)) as part:
        work(part)


def switch(output: Output) -> None:
    """All the PC's sound to this one. Calls go too, unless they were set to something of their own."""
    with _windows() as windows, _kept(windows):
        was, calls = _default(windows, 1), _default(windows, 2)
        with _kept(_made(POLICY, IPOLICY)) as policy:
            for role in ROLES if calls == was else ROLES[:2]:
                _call(policy, 13, (c_wchar_p, output.id), (c_int, role))
        if _default(windows, 1) != output.id:
            raise NoSound("Windows wouldn't switch the sound over.")


def set_level(output: Output, level: int) -> int:
    level = max(0, min(100, level))
    _with(output, IVOLUME, lambda part: _call(part, 7, (c_float, level / 100), (c_void_p, None)))
    return level


def set_mute(output: Output, on: bool) -> None:
    _with(output, IVOLUME, lambda part: _call(part, 14, (c_int, on), (c_void_p, None)))


def sounding(output: Output) -> bool:
    """Whether something is coming out of it this moment, such as a game."""
    peak = c_float()
    _with(output, IMETER, lambda part: _call(part, 3, (c_void_p, byref(peak))))
    return peak.value > FAINT


def label(output: Output, among: list[Output]) -> str:
    """"headphones", or its own name if there are two pairs."""
    return output.kind if output.kind != "other" and sum(o.kind == output.kind for o in among) == 1 else output.name


def are(words: str) -> str:
    return "are" if words.endswith("s") else "is"


def current(among: list[Output]) -> Output:
    now = next((o for o in among if o.current), None)
    if now is None:
        raise NoSound("I can't see any speakers or headphones on this PC.")
    return now


def pick(spot: str, among: list[Output]) -> Output | None:
    """The output somebody means. With two of a sort, the one in use."""
    fit = [o for o in among if o.kind == kind(spot)]
    return next((o for o in fit if o.current), fit[0] if fit else None)


def missing(spot: str, among: list[Output]) -> str:
    there = " and ".join(f"the {label(o, among)}" for o in among)
    return f"I can't see any {kind(spot)} on this PC." + (f" I can only see {there}." if there else "")


def question(among: list[Output]) -> str:
    """"Headphones or speakers, which one?", the one in use first. It mustn't end on one of them: the end of his own voice would be the answer."""
    words = [label(o, among) for o in sorted(among, key=lambda o: not o.current)]
    return f"{', '.join(words[:-1])} or {words[-1]}, which one?".capitalize()


def step(text: str) -> int:
    return 10 if re.search(r"\b(bit|little|touch)\b", text) else 35 if re.search(r"\b(lot|way)\b", text) else 20


def match(pattern: str, text: str) -> dict | None:
    """re.fullmatch, for patterns that use the same name in more than one place."""
    seen = {}

    def fresh(m) -> str:
        seen[m[1]] = seen.get(m[1], 0) + 1
        return f"(?P<{m[1]}_{seen[m[1]]}>"
    found = re.fullmatch(re.sub(r"\(\?P<(\w+)>", fresh, pattern), text)
    if not found:
        return None
    return {name: next((v for i in range(times) if (v := found[f"{name}_{i + 1}"])), None) for name, times in seen.items()}


def quiet_note(output: Output, among: list[Output]) -> str:
    """Worth adding when music is about to come out of something nobody would hear."""
    words = label(output, among)
    return f" But the {words} {are(words)} muted." if output.muted else f" But the {words} {are(words)} only at {output.level} percent." if output.level < 5 else ""


def hear(text: str) -> str | None:
    """How loud, muted or not, and which one is in use. What to say, once it's done, or None if it was about something else. Raises NoSound."""
    if re.fullmatch(WHICH, text):
        among = outputs()
        now = current(among)
        return f"The {label(now, among)}, at {now.level} percent{', but muted' if now.muted else ''}."
    for pattern in (HOW_LOUD, MUTE, LOUD):
        if (m := match(pattern, text)) is None:
            continue
        level = number(m["level"]) if m.get("level") else None
        if m.get("level") and (level is None or not re.search(r"\d|\b(to|at|volume|percent|per cent)\b", text)):  # "system one" isn't about the volume
            return None
        among = outputs()
        it = pick(m["spot"], among) if kind(m["spot"]) else current(among)
        if it is None:
            return missing(m["spot"], among) if kind(m["spot"]) != "monitor" else None
        words = label(it, among)
        if pattern == HOW_LOUD:
            return f"The {words} {are(words)} at {it.level} percent{', but muted' if it.muted else ''}."
        if pattern == MUTE:
            set_mute(it, not m["un"])
            return f"The {words} {are(words)} {'back on, at ' + str(it.level) + ' percent' if m['un'] else 'muted'}."
        if level is not None and not 0 <= level <= 100:
            return "Pick a number from 0 to 100."
        return louder(it, among, round(level) if level is not None else it.level + (step(text) if m["way"] in ("up", "louder") else -step(text)))
    return None


def louder(it: Output, among: list[Output], level: int) -> str:
    words = label(it, among)
    return f"The {words} {are(words)} at {set_level(it, level)} percent{', but muted' if it.muted else ''}."


if __name__ == "__main__":
    for o in outputs():
        print(f"{'*' if o.current else ' '} {o.name:30} {o.kind:12} {o.level:3}%{' muted' if o.muted else ''}{'  (sound coming out)' if sounding(o) else ''}")
