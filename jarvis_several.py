"""Two things in one sentence: "wake me at 7 and remind me at 8 to pack". Before this he did the first and dropped the rest without a word.

Part of cozmo_listen.py. It only cuts the sentence, where the next piece plainly begins an order or question of its own. Each piece then goes through his usual fixed rules, and one he couldn't
do is said, never passed over. "Remind me at 6 to post the letter and buy stamps" is one thing and stays whole.
Run it alone to see how sentences are cut:  .venv\\Scripts\\python.exe jarvis_several.py
"""

import re

A_LIST = r"(?:add|put|stick|pop) .+? (?:to|on|onto) .*?\blist\b"
BEGINS = (rf"(?:remind me\b|wake me\b|get me up\b|set (?:a|an|another|my)\b.*?\b(?:timer|alarm)\b|start (?:a|another)\b.*?\btimer\b|{A_LIST}|(?:cancel|stop|delete) .*?\b(?:timers?|alarms?|reminders?)\b"
          r"|(?:set |start )?(?:another|a new)(?: (?:one|1))? (?:for|at|in) |(?:set|start|make) (?:one|1) (?:for|at|in) |what(?:'s| is) (?:the (?:time|date|weather)|next|on (?:today|tomorrow)|on (?:my|the) (?:\w+ )?list)\b|how long (?:until|till|is left)\b)")
AT_TO = r"(?:at|in) [\w: ]{1,24}? to \w"  # "...and at 6 to ring the dentist"
CUT = re.compile(rf"(?:\W+(?:and|also|then|plus))+\W+(?:please )?(?={BEGINS}|{AT_TO})", re.IGNORECASE)
POLITE = r"^\W*(?:(?:hey|okay|ok|jarvis|please|can you|could you|will you|would you|so|right)\b\W*)*"
DAY = r"\b(?:today|tomorrow|tonight|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b"
WHEN = rf"\b(?:at|in|by|when|before|after|every|each|as soon as|on)\b|{DAY}"


LONG = r"(?:(?:about |around )?(?:an?|half an?|[\w-]+)(?: and a half)? (?:seconds?|minutes?|mins|hours?)(?: and (?:a half|[\w-]+ minutes?))?)"
CLOCK = r"(?=\d|(?:half|quarter|noon|midday|midnight|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty)\b)"
FRONT = r"\W*(?:(?:hey|okay|ok|jarvis|please|can you|could you|will you|would you|so|and|also|oh)\W+)*"
# Other ways of saying what he has a rule for: (the whole sentence, the words his rules know)
SAME_AS = [(re.compile(FRONT + way + r"(?:\W+(?:please|jarvis|thanks))*\W*", re.IGNORECASE), known) for way, known in (
    (r"i(?:'ve got to| have to| need to| want to|'d like to| must|'ve to) (?:be up|get up|wake up|be awake) (?:at|by|for|before) " + CLOCK + r"(?P<a>[\w:. ']+?)", "wake me at {a}"),
    (r"(?:don't|do not) let me (?:sleep|lie|stay in bed) (?:past|after|beyond|later than) " + CLOCK + r"(?P<a>[\w:. ']+?)", "wake me at {a}"),
    (rf"(?:let me know|give me a (?:shout|nudge|call)|nudge me|shout(?: at me)?|tell me|warn me|beep) (?:in|after) (?P<a>{LONG})", "set a timer for {a}"),
    (rf"(?:let me know|tell me|warn me|shout) when (?P<a>{LONG}) (?:is|are|has|have) (?:up|passed|gone|over)(?: by)?", "set a timer for {a}"),
    (r"(?:let me know|tell me|warn me|give me a shout) when it(?:'s| is| gets to) " + CLOCK + r"(?P<a>[\w: ']+?)", "remind me at {a} that it's {a}"),
    (r"(?:i need|i want|i'd like|give me|set|set up|make|put in) a reminder (?P<a>(?:to|about|for|at|in|when|that|every|before) .+?)", "remind me {a}"),
    (r"(?:don't|do not) let me forget (?P<a>(?:to|about|that) .+? (?:at|in|when|before|every|after) .+?)", "remind me {a}"),
    (r"(?:don't|do not) let me forget (?P<a>to .+?)", "add {a} to my to-do list"),
    (r"(?:we're|we are|i'm|i am|we've run|i've run|we have run|i have run) (?:all |nearly |almost |just )*out of (?P<a>(?!(?:time|luck|ideas|here|bed|money|breath|office|the|my|it|this|town|options|patience|charge|battery|control|space|room)\b)[a-z]+(?: [a-z]+){0,2})", "add {a} to my shopping list"))]


DICTATED = re.compile(r"\b(?:text|message|whatsapp|e-?mail|reply|respond|write|send|tell|say|saying|says|ask|invite|draft|post)\b", re.IGNORECASE)  # the ending may be part of what they want sent


CALLED = re.compile(r"^\W*(?:(?:(?:hey|hi|ok|okay)\W+)+jarvis\W+|jarvis(?:\s*[,.!]+\s*|\s+(?!(?:is|was|has|does|did|can't|won't|isn't|said|and|or)\b)))+(?=\w)", re.IGNORECASE)


def without_manners(text: str) -> str:
    """The order by itself. Called and asked in one breath, "Hey Jarvis, what's 20% off 60" still had his name in it, which one rule or another always tripped over."""
    text = re.sub(r"\b(first|second|third|last|next|other|another|new|that|this|set|make) 1\b(?!\d|[:.]\d| ?(?:seconds?|minutes?|hours?|days?|percent|o'?clock|[ap]\.?m)\b)", r"\1 one", text, flags=re.IGNORECASE)  # how he hears "set one for ten"
    return without_thanks(CALLED.sub("", text))


def without_thanks(text: str) -> str:
    """"Remind me at six to ring the bank, thanks" was read back as "ring the bank, thanks". After a pause only, or "remind me to say thanks" and "...to charge Jarvis" would lose their ends; "please" needs none."""
    if DICTATED.search(re.split(r"\bremind me\b", text, maxsplit=1, flags=re.IGNORECASE)[0]) and not re.match(r"\W*(?:(?:hey|ok|okay)\W+)?(?:jarvis\W+)?(?:can you |could you |please )*(?:(?:in|at) [^,;]{1,40}? )?remind me\b", text, re.IGNORECASE):
        return text
    bare = re.sub(r"(?:\s*[,.!;-]+\s*(?:please|jarvis|thanks(?: a lot| very much)?|thank you(?: very much)?|cheers|that's all)|\s+please(?: jarvis)?)+(?P<end>[\s.!?]*)$",
                  lambda m: "?" if "?" in m["end"] else ".", text, flags=re.IGNORECASE)
    return bare if len(re.findall(r"[\w']+", bare)) > 1 else text  # "yes, please" and "thanks, Jarvis" stay as they are


def other_words(text: str) -> str | None:
    """"Don't let me sleep past ten" is "wake me at ten". None if it isn't one of these."""
    text = " ".join(text.replace("\u2019", "'").split())
    for way, known in SAME_AS:
        if m := way.fullmatch(text):
            return known.format(a=re.sub(r"^for ", "about ", m["a"].strip(" .!?"))).replace("add to ", "add ")
    return None


TIME = r"(?:(?:half|quarter|five|ten|twenty|\d{1,2})(?: past| to)? )?(?:\d{1,2}(?:[:.]\d\d)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|noon|midnight)(?: ?(?:[ap]\.?m\.?|o'?clock))?"
TWICE = [re.compile(p, re.IGNORECASE) for p in (rf"remind me (?P<day>(?:today|tomorrow|tonight) )?at (?P<a>{TIME}),? and (?:again )?(?:at )?(?P<b>{TIME}) (?P<what>(?:to|that|about) .+)",
                                                rf"remind me (?P<day>(?:today|tomorrow|tonight) )?(?P<what>(?:to|that|about) .+?) at (?P<a>{TIME}),? and (?:again )?(?:at )?(?P<b>{TIME})\W*")]
SWAP = re.compile(r"(?:cancel|delete|remove|turn off|switch off|get rid of|scrap) (?P<old>(?:my|the) .*?\balarm\b.*?),? and (?:then |also )?(?:set|make) (?:one|1|another(?: (?:one|1))?|a new (?:one|1)|an alarm|it) (?:for|at) (?P<new>.+?)\W*", re.IGNORECASE)


def split(text: str) -> list[str]:
    """The pieces, each made whole enough to stand by itself. Just one when there's nothing to cut."""
    text = " ".join(text.replace("\u2019", "'").split())
    start = re.sub(POLITE, "", text, flags=re.IGNORECASE)
    if m := next((m for p in TWICE if (m := p.fullmatch(start))), None):
        return [f"remind me {m['day'] or ''}at {m[k]} {m['what']}" for k in "ab"]
    if not re.match(BEGINS, start, re.IGNORECASE):
        return [text]
    parts = [p.strip(" ,.") for p in CUT.split(start) if p and p.strip(" ,.")]
    for n in range(1, len(parts)):
        first, part = parts[n - 1], parts[n]
        if re.match(AT_TO, part, re.IGNORECASE):
            if not re.match(r"remind me\b", first, re.IGNORECASE):
                return [text]
            part = f"remind me {part}"
        elif m := re.match(r"(?:(?:set |start )?(?:another|a new)(?: (?:one|1))?|(?:set|start|make) (?:one|1)) (?P<how>(?:for|at|in) .+)", part, re.IGNORECASE):
            kind = re.search(r"\b(timer|alarm)\b", re.sub(r"\b(?:wake me|get me up)\b", "alarm", first, flags=re.IGNORECASE), re.IGNORECASE)
            if not kind:
                return [text]
            unit = re.search(r"\b(seconds?|minutes?|hours?)\b", first, re.IGNORECASE)
            bare = kind[1].lower() == "timer" and unit and not re.search(r"\b(seconds?|minutes?|hours?)\b", part, re.IGNORECASE)
            part = f"set {'an alarm' if kind[1].lower() == 'alarm' else 'a timer'} {m['how']}" + (f" {unit[1]}" if bare else "")
        elif re.match(r"remind me\b", part, re.IGNORECASE) and not re.search(WHEN, part, re.IGNORECASE) and re.match(r"(?:wake me|get me up|set (?:an|my) alarm)\b", first, re.IGNORECASE):
            part = re.sub(r"^remind me", "remind me when I get up", part, flags=re.IGNORECASE)
        day = re.search(DAY, first, re.IGNORECASE)
        if day and re.match(r"(?:remind me|wake me|set an alarm)\b", part, re.IGNORECASE) and re.search(r"\b(?:at|for)\b", part) and not re.search(DAY, part, re.IGNORECASE):
            part = re.sub(r"^(remind me|wake me|set an alarm)", rf"\1 {day[0]}", part, flags=re.IGNORECASE)  # tomorrow's, like the first
        parts[n] = part
    return parts


def hear(text: str, one) -> str | None:
    """one(part) does one piece and gives his answer, or None. What to say for them all, or None if this was one thing, or none of it is his."""
    if swap := SWAP.fullmatch(re.sub(POLITE, "", " ".join(text.replace("\u2019", "'").split()), flags=re.IGNORECASE)):
        moved = one(f"move {swap['old']} to {swap['new']}")  # "cancel my 9 o'clock alarm and set one for 10" took off the 9 and set nothing. Moved, it stays on its day
        if moved and moved.startswith("Alarm moved"):
            return moved
    parts = split(text)
    if len(parts) < 2:
        same = other_words(text)
        return one(same) if same else None
    said = [one(p) for p in parts]
    if not any(said):
        return None
    left = [p for p, s in zip(parts, said) if not s]
    return " ".join(dict.fromkeys(s for s in said if s)) + (f" The other part I haven't done. Say it by itself: {', and '.join(left)}." if left else "")


if __name__ == "__main__":
    for phrase in ("I need to be up at 8", "I have to be up by half seven tomorrow", "don't let me sleep past ten", "let me know in 20 minutes", "tell me when 10 minutes are up", "give me a shout in half an hour", "nudge me in an hour and a half", "Jarvis, tell me when it's six",
                   "I need a reminder to ring the bank at 5", "don't let me forget to ring the bank at 5", "don't let me forget to ring the bank", "we're out of milk", "I've run out of brown bread", "tell me when it's quarter to nine", "NOT THESE:", "I'm out of time", "I want to get up early",
                   "tell me in a word what it means", "let me know when Tom writes", "tell me when it's raining", "tell me when it's over", "I'm out of the house", "I need to be up at the lab", "don't let me forget my keys"):
        print(f"{phrase:86} {other_words(phrase) or '-'}")
    for phrase in ("wake me at 7 and remind me at 8 to pack", "Wake me at 7 and remind me to pack.", "wake me at 7 tomorrow and remind me at 8 to pack", "add milk to my shopping list and remind me at six to go to the shop",
                   "set a timer for 10 minutes and add pasta to my shopping list", "remind me at 5 to ring the bank and at 6 to ring the dentist", "set a timer for 5 minutes and another for 10", "cancel the timer and set a new one for 5 minutes",
                   "what's the weather and what's next", "Hey Jarvis, add milk and bread to my shopping list, and set an alarm for 7", "remind me when I get home to feed the cat and set an alarm for 7",
                   "ONE THING EACH:", "remind me at 6 to post the letter and buy stamps", "add milk and bread to my shopping list", "wake me at 7 and 7:15", "remind me to ring the bank and the dentist", "add salt and vinegar to the list", "email Tom and remind me at 6",
                   "remind me at 6 to ring the bank and at least try the bank", "set a timer for an hour and a half", "remind me in two hours and ten minutes to move", "tell Tom I'll wake him and set an alarm"):
        print(f"{phrase:86} {' | '.join(split(phrase))}")
