# Jarvis on your Windows laptop

About 5 minutes. The PC at home has to be on. Nothing is stored on the laptop except the address and the window's place.

## 1. Join the laptop to Tailscale

1. On the laptop, open https://tailscale.com/download/windows and run the installer. It picks the ARM version by itself.
2. Click the Tailscale icon by the clock and choose **Log in**. Use the **same account as on your phone**. Any other account can't open Jarvis.
3. Leave the options as they are. No exit node, and nothing about Funnel.

To check: open Jarvis's address in Edge, the one your phone uses, which ends in `.ts.net`. The app should appear.

## 2. Install the program

1. In Edge, on that page: **Today**, then **Files**, then **Jarvis-laptop.zip**, then **Save**.
2. Right-click the zip in Downloads, choose **Extract All**, and move the folder somewhere it can stay, such as Documents.
3. Open **Jarvis.exe** in that folder. The first time, Windows says "Windows protected your PC", because the program was made at home and isn't signed by a company. Choose **More info**, then **Run anyway**.
4. It opens straight to Jarvis. If it asks where he is, type the address from step 1.
5. Right-click its icon by the clock and tick **Start with Windows**.

If Windows refuses with no "Run anyway", Smart App Control is on. Don't turn it off for this: use the way without a program, below.

## Using it

- **Ctrl+Alt+J** opens it from anywhere, ready to type. The same keys hide it again.
- Drag files on to the window, or paste a screenshot, to send them with a question.
- Closing the window only hides it. To end it, right-click its icon by the clock and choose **Quit**.
- Hidden, it goes to sleep after 5 seconds. After 15 minutes it closes the browser part, and about 3 MB is left.
- Alerts still come to your phone, not to the laptop.
- The app itself is updated at home, so it's always the newest. Only this window would ever need a new copy.

## Without a program

In Edge, open the address, then the **...** menu, **More tools**, **Apps**, **Install this site as an app**. You get the same app in its own window, without Ctrl+Alt+J.

## If it can't reach the PC

- Is Tailscale by the clock connected, and with the right account?
- Is the PC on, and is the app running on it (`start_app.cmd`)?
- If the page says you aren't allowed in, the laptop is signed in to Tailscale with another account.

## Taking it off

Untick **Start with Windows**, choose **Quit**, then delete the folder and `%LOCALAPPDATA%\Jarvis`. If you lose the laptop, remove it on Tailscale's **Machines** page and it can't open Jarvis any more.
