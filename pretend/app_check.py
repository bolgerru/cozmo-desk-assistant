"""Checks the phone app's files, approval cards and reminders offline, in a temporary folder. No robot, no Claude, nothing sent.

Run:  .venv\\Scripts\\python.exe pretend/app_check.py
"""

import io
import json
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jarvis_files as F, jarvis_actions as A
from jarvis_remind import Reminders
T = Path(tempfile.mkdtemp())
F.FOLDER=T/"files"
bad=0
def ok(n,c):
    global bad
    if not c: bad+=1; print("FAIL",n)
sv=lambda n,b:F.save(n,io.BytesIO(b),len(b))
for n in ["../../evil.py","C:\\x\\..\\a.txt","con.txt","  .hid","a\u202efdp.exe","x"*300+".pdf","a:b.txt","","\x00"]:
    got=sv(n,b"hi"); ok(("clean",n,got), F.find(got) and "/" not in got and "\\" not in got and ":" not in got and (F.FOLDER/got).parent==F.FOLDER)
ok("second",(sv("n.txt",b"1"),sv("n.txt",b"2"))==("n.txt","n (2).txt"))
for n in ["../unit.py","..","","n.txt:stream","files/n.txt","C:/Windows/win.ini",None,5]: ok(("find",n),F.find(n) is None)
try: F.save("s.txt",io.BytesIO(b"abc"),10); ok("short",0)
except ValueError: pass
ok("no parts",not list(F.FOLDER.glob("*.part")))
def z(n,d):
    b=io.BytesIO()
    with zipfile.ZipFile(b,"w",zipfile.ZIP_DEFLATED) as q: [q.writestr(k,v) for k,v in d.items()]
    return sv(n,b.getvalue())
W='xmlns:w="http://w"'
z("d.docx",{"word/document.xml":f"<w:document {W}><w:body><w:p><w:r><w:t>Hello </w:t></w:r><w:r><w:t>there</w:t></w:r></w:p></w:body></w:document>"})
ok("docx","Hello there" in F.blocks(F.find("d.docx"))[0]["text"])
z("s.xlsx",{"xl/sharedStrings.xml":"<sst><si><t>Name</t></si></sst>","xl/worksheets/sheet1.xml":'<worksheet><sheetData><row><c r="A1" t="s"><v>0</v></c><c r="B1"><v>42</v></c></row></sheetData></worksheet>'})
ok("xlsx","A1: Name | B1: 42" in F.blocks(F.find("s.xlsx"))[0]["text"])
z("bomb.docx",{"word/document.xml":"a"*70_000_000}); ok("bomb","couldn't be read" in F.blocks(F.find("bomb.docx"))[0]["text"])
sv("junk.jpg",b"nope"); ok("junk","couldn't be read" in F.blocks(F.find("junk.jpg"))[0]["text"])
sv("p.zip",b"PK"); ok("zip","can't be read here" in F.blocks(F.find("p.zip"))[0]["text"])
ok("show",F.show()[0]["name"] and all(not r["name"].startswith(".") for r in F.show()))
# actions
j=lambda **k:"ACTION "+json.dumps(k)
two=j(do="create_event",args={"summary":"A","startTime":"2027-01-05T15:00:00","endTime":"2027-01-05T16:00:00"})+"\n"+j(do="remind",args={"text":"x","at":"2027-01-05T15:00:00"})
ok("two",len(A.parse_actions(two))==2)
ok("card",A.card(A.parse_actions(two)[0])["rows"]==[["Title","A"],["When","Tuesday 5 January 2027, 15:00 to 16:00"]])
allday=j(do="create_event",args={"summary":"A","startTime":"2027-01-05T00:00:00","endTime":"2027-01-06T00:00:00","allDay":True})
ok("allday",A.card(A.parse_actions(allday)[0])["rows"][1]==["When","All day, Tuesday 5 January 2027"])
def refuses(n,t,f=A.parse_actions):
    try: got=f(t)
    except A.BadAction: return
    ok(n,0)
refuses("backwards",j(do="create_event",args={"summary":"A","startTime":"2027-01-05T15:00:00","endTime":"2027-01-05T14:00:00"}))
refuses("extra arg",j(do="send_email",args={"to":["a@b.c"],"subject":"s","body":"b","bcc":["x@y.z"]}))
refuses("odd action",j(do="forward",args={}))
refuses("one bad of two",two+"\n"+j(do="zzz",args={}))
withf=j(do="send_email",args={"to":["a@b.c"],"subject":"s","body":"b","files":["n.txt"]})
ok("files app",A.parse_actions(withf)[0]["args"]["files"]==["n.txt"])
refuses("files aloud",withf,A.parse_action); refuses("remind aloud",j(do="remind",args={"text":"x","at":"2027-01-05T15:00:00"}),A.parse_action)
ok("aloud same",A.parse_action(j(do="whatsapp",args={"chat":"M","text":"t"}))["do"]=="whatsapp" and A.parse_action("hello") is None and A.parse_actions("hello")==[])
ok("every card",set(A.CARDS)==set(A.DONE)==set(A.WRITES)|set(A.APP_ONLY))
# reminders
now=[time.time()]; R=Reminders(T/"r.json",now=lambda:now[0]); say=lambda t:R.hear(t)
ok("set", all((say("remind me in 10 minutes to ring the bank"), say("set a timer for 5 minutes"), say("remind me at 6 to post the letter")))); ok("left on it", "5 minutes left" in say("how long is left on the timer"))
ok("wake", "too quiet" in say("wake me at 7")); ok("not mine",say("what's on tomorrow") is None and say("remind me on friday to call") is None)
ok("which", "more than one" in say("cancel the reminder")); ok("that one", say("cancel the reminder about the bank") == "Cancelled."); ok("left",len(R.items)==2)
ok("reload",Reminders(T/"r.json").items==R.items)
out=[]; now[0]+=301; R.step(lambda *a:out.append(a) or 0); ok("kept when refused",len(R.items)==2); R.step(lambda *a:out.append(a) or 1); ok("waits",len(out)==1)
now[0]+=61; R.step(lambda *a:out.append(a) or 1); ok("sent",len(R.items)==1 and len(out)==2)
# answers from the app said aloud, only with the owner there
import jarvis_home, jarvis_link, jarvis_talk
L, there, quiet = jarvis_link.Link(), [True], [False]
L.near, L.resting = lambda: there[0], lambda: quiet[0]
ok("said once", L.tell("You have **two** things:\n- Rowing at 5\n- [Essay](https://x.y/z)") and L.to_say() == "You have two things: Rowing at 5. Essay." and L.to_say() is None)
there[0] = False; ok("not there", not L.tell("Hello.") and L.words is None); L.mine = True; ok("moves silently", L.silent())
there[0] = True; ok("moves aloud", not L.silent()); L.tell("Hello."); there[0] = False; ok("just left", L.to_say() is None and L.words is None); there[0] = True
quiet[0] = True; ok("told to be quiet", not L.tell("Hello.")); quiet[0] = False
L.tell("Hello."); L.words = L.words[0] - 60, "Hello."; ok("too late", L.to_say() is None)
L.ordered = time.monotonic(); ok("busy moving", not L.tell("Okay.")); L.ordered = -1e9
L.tell("This is a sentence that goes on for a bit. " * 20); long = L.to_say(); ok("short enough", len(long) < 360 and long.endswith("bit. The rest is in the app.")); ok("nothing", not L.tell(" \n**"))
jarvis_talk.SAVED = T / "talk.jsonl"; jarvis_talk.told = "Hello."; jarvis_talk.said("Hello."); ok("not kept twice", not jarvis_talk.SAVED.exists() and jarvis_talk.told == "")
H = jarvis_home.Home.__new__(jarvis_home.Home); H.here, H.looked = True, 1000.0; ok("near", H.near(1100) and not H.near(1700)); H.here = None; ok("not known", not H.near(1001)); H.here = False; ok("gone", not H.near(1001))
# repeating reminders are his
import jarvis_app as P
state = {}
P.him = lambda how, path, *a, **k: (200, json.dumps({'own': state} if path == '/state' else {'order': True, 'say': 'Okay, every weekday.'}).encode(), '')
every = 'remind me every weekday at 9 to stretch'
ok('needs a restart', 'restart' in P.repeating(every)); state['repeats'] = []; ok('repeats', P.repeating(every) == 'Okay, every weekday.'); ok('once', P.repeating('remind me at 6 to stretch') is None)
# two orders in one sentence
P.notes, P.reminders, P.moments = P.Notes(T / 'notes.json'), Reminders(T / 'r2.json'), P.jarvis_when.When(None)
P.alerts.kept = {**P.alerts.kept, 'phones': ['x']}  # in memory only
P.find_claude = lambda: (_ for _ in ()).throw(RuntimeError('no Claude here'))
said = P.talk.answer('add milk to my shopping list and remind me at six to ring the bank', [])
ok(('both', said), 'milk' in json.dumps(P.notes.show()) and [i['what'] for i in P.reminders.show()] == ['ring the bank'])
said = P.talk.answer('remind me at 6 to post the letter and buy stamps', []); ok(('one', said), len(P.reminders.show()) == 2)
shutil.rmtree(T, ignore_errors=True)
print(f"{bad} wrong" if bad else "All good.")
sys.exit(bool(bad))
