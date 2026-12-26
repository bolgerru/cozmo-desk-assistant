# Pretend Cozmo

`pretend_cozmo.py` runs the real driving code (`cozmo_alive.py` and what it uses) against a made-up robot and desk, so changes can be tried without him.
It opens no connection to him, and says so at the end if any of his real files changed while it ran.

    .venv\Scripts\python.exe pretend\pretend_cozmo.py outing --all

`logo_real.png` (not included) can be a real picture of his charger for the pretend camera to draw the logo on. Without it he sees a plain wall.

What it is good for: finding crashes, bad choices, and getting stuck. What it can't tell: real times, real grip, or whether a real picture is read right.
The block pictures are not simulated: it hands him block positions with some error added.
