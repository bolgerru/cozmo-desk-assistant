# Cozmo desk assistant

An old Anki Cozmo turned into a desk assistant that lives on a Windows PC. Say "Jarvis" and he answers. Left alone, he wanders a measured part of the
desk, lifts his blocks as weights, and drives himself back on to his charger.

A hobby project, built with [Claude Code](https://claude.com/claude-code) on [pycozmo](https://github.com/zayfod/pycozmo). No phone and no Anki app or cloud.
Not connected with Anki, Digital Dream Labs, Spotify or Anthropic.

## What he can do

- **Talk.** Hears "Jarvis" or "Hey Jarvis" through a USB microphone, turns speech into words on the PC (Whisper), and answers in an offline voice (Kokoro).
  You can talk over him, and carry on without saying his name again.
- **Help.** Timers, alarms, lists, focus sessions, sums and the weather by fixed rules, with no AI. Anything else goes to Claude, which can look things up
  in mail, calendar and messages, read-only.
- **Remember.** "Remind me when I get home to...", "every weekday at nine", "wake me an hour before my first lecture", "move my alarm to 8", "I got the milk", "what's next?", "cancel that", and two orders in one sentence.
- **Keep your deadlines.** Reads Blackboard three times a day through a read-only extension of your own, and lists what is due in the phone app.
- **Ask first.** Sending or changing anything is read back from the real details and needs a spoken yes, or a tap on a card in the phone app. A hook then allows that one exact call, once.
- **Get about.** Parks himself by reading the logo on his charger with his camera, and stays inside a fence worked out from your desk's measurements.
- **Handle blocks.** Finds them by camera, lifts, stacks, unstacks, rolls and carries them, and does chin-ups on one.
- **Spotify.** Play, pause, skip and "what's playing", with a playbar on his face. He is only a remote control.
  Asks "headphones or speakers?" when he can't tell, switches the PC's sound over, and sets how loud each is.
- **Notice you.** Once your phone is paired with the PC, he knows by Bluetooth whether you're about. Coming home, he asks how the exam went or reminds you of something, written afresh each time by a Claude that sees your calendar and lists but never your messages.
- **Phone app.** A page served by the PC (`start_app.cmd`): your day, your lists, what was said, what he has learned, typed questions, a live view
  through his camera with what he recognises outlined, a map of what he knows of the desk, and alerts when he is stuck or a deadline is near. Buttons, taps on the map and typed orders move him, inside the same
  fence as ever. Tried on a pretend desk so far; `MAY_MOVE` in `jarvis_link.py` switches it off. It is reached
  through [Tailscale](https://tailscale.com), only by your own login: `tailscale serve --bg 47560`. Never use `tailscale funnel`, which is the open internet.
- **Laptop program.** The same app in a small native window for Windows on ARM, in Rust ([laptop/INSTALL.md](laptop/INSTALL.md)): Ctrl+Alt+J from anywhere, files by drag and drop. Build it with `laptop/build.cmd`.
- **Learn.** Keeps notes of what worked (speed, aim, how far his treads skid) and picks what works best.
- **Mend himself.** `jarvis_fix.py` starts a Claude session on his own code when something goes wrong, in a separate copy with no web and none of your services. A change only counts once every program loads and the pretend
  robot gets home. It uses your Claude plan: create a file called `fix.hold` to keep it from starting.

## Warning: he can fall off your desk

He has one edge sensor, at the front, facing down. Nothing senses a drop behind him or at his sides.

The measurements in `cozmo_desk.py` are for **one particular desk**. Measure yours and change them before anything drives. Put a cushion under the edge
and stay within reach. Only `cozmo_explore.py`, `cozmo_desk.py` and `cozmo_alive.py` drive.

## Setting up

You need a Cozmo, his charger, Windows 11, Python 3.14, a USB microphone, and a Wi-Fi adapter to spare: Cozmo is his own access point, so your internet has to
come another way, such as Ethernet. For answers from Claude, you also need [Claude Code](https://claude.com/claude-code), signed in.

    py -3.14 -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt

1. Copy `owner.example.json` to `owner.json` and fill it in. It stays on your PC.
2. Put the models in `models/`. They are not included:
   - `whisper/`: faster-whisper `base.en`, and `turbo` if you have an Nvidia card
   - `kokoro/`: `kokoro-v1.0.onnx` and `voices-v1.0.bin` from [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx), `config.json` from hexgrad/Kokoro-82M
   - `voice/`: Piper's `en_GB-alan-medium`
   - `face/`: OpenCV's `face_detection_yunet_2023mar.onnx`
   - `wake/`: [openWakeWord](https://github.com/dscripka/openWakeWord)'s `hey_jarvis_v0.1`, `embedding_model`, `melspectrogram` and `silero_vad`
3. Wake Cozmo on his charger, raise and lower his lift by hand to see his Wi-Fi name and password, and join it in Windows.
4. `cozmo_test.py` checks his battery, head and sound, with his wheels still.
5. `cozmo_listen.py` is the voice helper alone. `cozmo_alive.py` is everything, wheels included.

Mail, calendar and messages use whatever Claude Code is connected to. The names are in `jarvis_tools.py`.

**Spotify:** controlling it on the same PC needs nothing. For other devices, or to play something by name, make an app on
[developer.spotify.com](https://developer.spotify.com/dashboard) with the redirect address `http://127.0.0.1:8898/callback` (the app's owner needs Premium), then run
`jarvis_spotify.py --link CLIENT_ID`.

## Trying it without a robot

    .venv\Scripts\python.exe pretend\pretend_cozmo.py outing --all

This runs the real driving code against a made-up robot and desk. It opens no connection to Cozmo.

## How it is kept safe

- The Claude that can read mail and messages has no web access and can't drive him. The one with the web gets only the words you spoke.
- Moves come only from what the microphone heard or a button in the owner's phone app, never from a message, an email or a web page, and pass the fence checks whoever asked for them.
- One thing happens without a yes: a to-do can be crossed off on the word of an email or message, and only if plain code finds the quoted proof in it. He tells you, and you can put it back.
- The app's live camera keeps only the newest picture, in memory, while somebody is watching. His back lights turn red meanwhile.
- Microphone sound is never saved. The words of what he answered are, on the PC only, for the phone app. Camera pictures go to Claude only when you ask something that needs them. Pictures for finding his way are kept on the PC.
- If the program driving him dies, `cozmo_guard.py` stops his wheels. His own firmware takes about 5 seconds to notice.

Codes such as `r84` or `a17` in the comments are numbers of test runs.
