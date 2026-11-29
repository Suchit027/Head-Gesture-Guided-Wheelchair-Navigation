# Head Gesture Guided Wheelchair Navigation

A virtual training environment for people with neck-down paralysis to practise
driving a head-gesture-controlled wheelchair before using a real one.

A webcam watches your head, and the direction you move it drives a wheelchair
through a 3D environment that you can shape to match the corridor or ward you
actually use. There are two ways to track the head, chosen when you start it:

| | **Face** (default) | **Marker** (`--method marker`) |
|---|---|---|
| On your head | nothing | a small green ball on an elastic band |
| Setup each session | none — no calibration | set a neutral position |
| Gestures | **turn or tilt** left/right, **nod** up/down | tilt so the ball moves |
| Works best with | your face clearly lit and in view | a matte ball, no other green in shot |

Face mode is the quicker start, and uses Google's MediaPipe face tracking.
Marker mode is the more forgiving of poor lighting and of masks or headgear that
hide the face.

> **Developers:** architecture, design decisions and gotchas live in
> [DEVELOPER.md](DEVELOPER.md). Superseded experiments are in
> [prototypes/](prototypes/README.md).

---

## Contents

- [What you need](#what-you-need)
- [Starting the simulator](#starting-the-simulator)
- [Your first session](#your-first-session)
- [Driving](#driving)
- [Building your own environment](#building-your-own-environment)
- [Tuning](#tuning)
- [Shutting down](#shutting-down)
- [Troubleshooting](#troubleshooting)
- [Platform notes](#platform-notes)

---

## What you need

| | |
|---|---|
| **Python** | 3.9 or newer — from [python.org](https://www.python.org/downloads/) (on Windows, tick *Add python.exe to PATH*). On Windows, `Install.bat` installs it for you. |
| **Node.js** | 18 or newer, from [nodejs.org](https://nodejs.org) — needed **once**, to build the simulator. Not needed at all if your copy of the project already has an `out` folder. |
| **Webcam** | any built-in or USB camera |
| **Internet** | for the first start only (downloads packages and the face model) |
| **A green ball** | marker mode only — matte, roughly 4–7 cm across, on an elastic band |

Face mode does not run on **Intel Macs** (MediaPipe does not support them);
use marker mode there. Apple-silicon Macs, Windows and Linux are fine.

For marker mode: matte beats glossy — a shiny highlight can split the ball into
two blobs and confuse the tracker. Avoid wearing green, and avoid green objects
behind you.

---

## Starting the simulator

**Windows, first time: double-click `Install.bat`** in the project folder. It
sets up everything face mode needs: Python, Node.js (only if the simulator is
not built yet), the `.venv` Python environment with its packages, the simulator
build and the face model. It checks for each one first and installs only what
is missing — an existing 64-bit Python 3.9–3.12 or Node.js 18+ is used as is.
The first run takes several minutes and needs the internet; Windows may ask for
permission once, if Node.js has to be installed. Running it again is harmless.
If it stops with an error, `install.log` in the project folder has the details.
Then start the simulator with `Start.bat`, as below.

**Double-click `Start.command`** (macOS) or **`Start.bat`** (Windows) in the
project folder. That's it.

A window opens showing progress, and when everything is ready the simulator
opens in your browser at <http://localhost:5001/>. **Keep that window open
while you use the simulator; close it to stop.** The camera turns off when you
do.

The first start sets everything up and takes a few minutes. Later starts take a
couple of seconds.

**From a terminal instead**, in the project folder:

```bash
python3 start.py                  # face tracking — no ball (default)
python3 start.py --method marker  # green-ball tracking
python3 start.py --camera 1       # use a USB webcam instead of the built-in one
python3 start.py --help           # everything else
```

> **macOS, first start:** you will be asked to let Terminal use the camera.
> Allow it, then close the window and start again — the permission only takes
> effect on the next start. If you missed the prompt, see
> [Platform notes](#platform-notes).
>
> **macOS, "cannot be opened because it is from an unidentified developer":**
> right-click `Start.command` → **Open** → **Open**. Only needed once.

Starting it again while it is already running just opens the browser again.

---

## Your first session

In the simulator, go to the **Head** tab. The camera view is at the top so you
can watch yourself while you set up.

**Face mode (default):**

1. **Enable Head Control** — the status should turn green and read `Tracking`.
2. **Start Simulation**.

Nothing to calibrate: sit facing the screen and that is neutral.

**Marker mode:**

1. Put the ball on and check the tracking (below).
2. **Enable Head Control** — the status should turn green and read `Tracking`.
3. Face straight ahead and press **Set neutral position**.
4. **Start Simulation**.

In marker mode, step 3 is the one people skip. Every gesture is measured as
movement *away from* that neutral position, so if you set it while looking off
to one side, the chair will pull to that side constantly.

You can switch between the Session, Environments and Head tabs freely; head
control keeps driving.

### Checking the marker tracking

*Marker mode only.* Open **<http://localhost:5001/diagnostics>** — the
tracker's own check page, and the fastest way to tell a tracking problem from
an app problem. Put the ball on, face the camera, and confirm:

- a **red circle** follows the ball
- the **inset in the bottom-right corner** shows the ball as a solid white blob
  — this is what the colour filter sees, and if the ball is not clearly white
  there, no amount of head movement will work
- after a couple of seconds a **yellow box** appears — your neutral zone
- the banner reads `Direction: none` when still, and changes as you move

Do not continue until the red circle tracks reliably. If it does not, see
[Troubleshooting](#troubleshooting).

### Without a camera

The simulator also drives with the **arrow keys** whenever head control is not
driving — the easiest way to explore it or lay out a route before a session.

---

## Driving

Move your **head**, not just your eyes.

| Face mode | Marker mode | Effect |
|---|---|---|
| Nod **up** (chin up) | Tilt so the ball goes **up** | Accelerate |
| Nod **down** | Tilt so the ball goes **down** | Slow down, then reverse |
| **Turn** or **tilt** (ear to shoulder) left / right | Tilt **left / right** | Steer, without changing speed |
| Face the screen | Ball inside the yellow box | Coast gently to a stop |

In face mode the camera view has a small joystick inset in the corner: the red
dot is your head, and a command is issued when it leaves the yellow square. In
marker mode the ball has to leave the yellow box around your neutral position.

Two behaviours that are deliberate and worth knowing:

**Steering keeps your speed.** Turning left or right does not slow you down —
only up and down change it. The tracker reports one direction at a time, so if
steering cost speed you would have to keep alternating between "accelerate" and
"turn".

**Holding still coasts to a stop.** Back in the neutral position the chair
slows gently (about 0.3 m/s every second) and stops; it does not keep going. To
keep moving, keep the "up" gesture held — or keep steering, which holds speed.

This is deliberate, for safety: the chair only moves while you are asking it
to, so a missed gesture or a lost face makes it stop rather than run on, as a
real wheelchair joystick stops when released. The stop is gentle rather than
sudden so it does not jolt you; nod down to stop sooner.

**Steering from a standstill creeps forward.** Holding left or right brings the
chair up to a slow walk on its own, so getting round a corner does not mean
alternating between "accelerate" and "turn". Tilting down always overrides it,
down to a full stop and into reverse.

**Turns start gently.** Each new left or right begins slowly and builds to a
full-rate turn over about a second. A quick flick makes a small correction
(roughly 10–20°), which is enough to ease back toward the middle of a path. To
take a corner, keep holding the gesture.

The **speed limit** control sets a ceiling for the whole session. Start low —
0.5 m/s — and raise it as you get comfortable. The world is scaled to a real
powered wheelchair: about 1.5 m/s top speed and paths 1.2–1.8 m wide.

**Arrow keys work whenever head control is not driving**, which is useful for
checking a route before a session.

---

## Building your own environment

Three practice routes ship with the app: a rectangular corridor loop, a
cornerless ring, and a city block.

Beyond those, **Environments → Draw new environment** opens a top-down editor
where you click out a route on a grid marked in metres — so you can recreate the
actual loop of your own hallway or ward and practise that. The line you draw is
the **centre** of the path; the floor, kerbs and surroundings are generated
around it.

Corners are rounded to a radius you choose so they stay drivable. The editor
refuses paths that cross themselves and warns about hairpins or sections
narrower than the path itself. Environments are saved in your browser, and can
be exported and imported as JSON files to move between machines.

---

## Tuning

### Face mode: how far to turn, tilt or nod

Commands are issued once your head is turned, tilted or nodded past a
threshold, in degrees. Defaults are **18° turn**, **15° tilt** and **12° nod** —
nodding is smallest because most people have less comfortable up/down movement.
Lower them for someone with limited neck movement; raise them if ordinary
glances at the screen steer the chair. Adjust live, while the simulator runs:

```bash
curl -X POST localhost:5001/settings -H 'Content-Type: application/json' \
  -d '{"thresholds": {"yaw": 14, "roll": 12, "pitch": 10}}'
```

`yaw` is turning, `roll` is tilting, `pitch` is nodding; values are clamped to
3–60°, and `0` switches an axis off. The current angles are printed on the
camera view (`turn +3  nod -1  tilt +2 deg`), which is the easiest way to pick a
value: hold the gesture you want to use and read off the number.

Turning and tilting both steer — whichever is further past its threshold wins.
If a user only wants one of them, switch the other off, e.g. `{"roll": 0}` to
steer by turning alone.

**Camera off to one side?** Face mode measures angles relative to the camera, so
if looking at the screen means looking well away from the camera, the chair will
steer constantly. Face the screen and run
`curl -X POST localhost:5001/calibrate` to make that pose neutral;
`curl -X POST localhost:5001/settings -H 'Content-Type: application/json' -d '{"resetCalibration": true}'`
undoes it. With the camera on top of the monitor you never need this.

### Marker mode: the neutral zone (the yellow box)

While the ball is inside the box you count as holding still. Its size is the main
comfort setting.

| Too small | Too big |
|---|---|
| Ordinary swaying issues commands; the chair feels twitchy | Steering needs large, tiring head movements |

Adjust it live, without restarting:

```bash
curl -X POST localhost:5001/settings -H 'Content-Type: application/json' \
  -d '{"deadZone": {"x": 0.12, "y": 0.10}}'
```

Values are fractions of the camera frame, clamped to 0.01–0.35. Defaults are
`x: 0.09`, `y: 0.075`. Vertical is smaller than horizontal on purpose — most
people have less comfortable up/down neck movement than side to side.

### Marker mode: the colour filter

If the ball is not a solid white blob in the corner inset, the lighting does not
match the default green range. Widen it:

```bash
curl -X POST localhost:5001/settings -H 'Content-Type: application/json' \
  -d '{"lower":[35,60,40],"upper":[95,255,255]}'
```

`GET /status` reports the current settings for whichever method is running.

---

## Shutting down

**Close the window that `Start` opened** (or press Ctrl-C in it). The camera
light goes out.

It also goes out on its own a couple of minutes after you close the simulator's
browser tab, even with that window still open. Starting again is just another
double-click.

To confirm nothing still holds the camera: `lsof | grep VDC` on macOS. Entries
for `ControlCenter` and `avconferenced` are normal system processes and do not
mean the camera is on.

---

## Troubleshooting

| What you see | What to do |
|---|---|
| `Start` window says `Could not start: …` | The message says what is missing — usually Python or Node.js not installed, or no internet on the first start. Fix it and double-click `Start` again. |
| `Cannot reach the tracking backend` | The `Start` window was closed, or it stopped after the browser tab had been closed for a while. Double-click `Start` again. |
| `Backend running, but no camera` | Camera permission not granted (see [Platform notes](#platform-notes)), or another app — Teams, Zoom, a browser tab — is holding the camera. Close it, then close and restart `Start`. With a USB webcam, try `--camera 1`. |
| `Face not visible` | Face the camera, and light your face from the front — a bright window behind you leaves the face in shadow. Very strong turns (beyond ~60°) lose the face; the chair keeps its last command for 0.3 s, then coasts to a stop. |
| `Could not download the face model` | The first face-mode start needs internet once. Run the `curl` command it prints, or copy `backend/models/face_landmarker.task` from another machine. |
| `Face mode needs MediaPipe` | On an Intel Mac, use `--method marker`. Otherwise delete the `.venv` folder and start again. |
| Face mode steers on its own | The camera is off to one side — see [Camera off to one side?](#face-mode-how-far-to-turn-tilt-or-nod). Or a threshold is too low for your posture: read the `turn` / `tilt` angles while holding still and raise `yaw` or `roll`. |
| Face mode: nodding does nothing, or speeds up on its own | Read the `nod` angle on the camera view while holding still. If it is far from 0, either re-centre or adjust `pitch`. |
| `Green marker not visible` | Check the corner inset on <http://localhost:5001/diagnostics>. If the ball is not white there, retune the [colour filter](#marker-mode-the-colour-filter) or improve the lighting. |
| Ball detected but the chair drifts | Re-do **Set neutral position** while facing straight ahead. |
| The chair feels twitchy | Make the [neutral zone](#marker-mode-the-neutral-zone-the-yellow-box) bigger. |
| Steering is hard work | Make the neutral zone smaller. |
| Two green things in shot | The largest one wins. Remove the other. |
| `403 Forbidden` from the backend | You are on port 5000, which macOS AirPlay Receiver takes. Use 5001. |
| `port 5001 is used by another program` | Start with `python3 start.py --port 5002`; the simulator is then at <http://localhost:5002/>, and the `curl` commands under [Tuning](#tuning) need the same port. |

---

## Platform notes

The stack is cross-platform. Where the platforms genuinely differ:

| | macOS | Windows | Linux |
|---|---|---|---|
| Camera backend | AVFoundation | DirectShow, then Media Foundation | V4L2 |
| Granting camera access | System Settings → Privacy & Security → Camera → enable your terminal | Settings → Privacy & security → Camera → allow desktop apps | add your user to the `video` group |
| Port 5000 | taken by AirPlay Receiver — the backend uses 5001 | usually free | usually free |

The camera backend is picked automatically, and the `Start` window names the one
it used (`Camera opened via …`). On Windows it tries DirectShow before Media Foundation,
because MSMF is OpenCV's default there but often takes several seconds to open a
built-in webcam, or fails on it entirely.

> Windows support — including `Install.bat` and `Start.bat` — is implemented and reasoned about
> but **has not been tested on a Windows machine**.
