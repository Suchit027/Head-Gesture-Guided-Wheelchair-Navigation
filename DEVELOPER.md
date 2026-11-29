# Developer notes

Everything about this repo that is not "how do I run it". For setup and daily
use, see [README.md](README.md).

- [Repository layout](#repository-layout)
- [Architecture](#architecture)
- [Design decisions worth not undoing](#design-decisions-worth-not-undoing)
- [The heading/yaw convention — read before touching rotations](#the-headingyaw-convention--read-before-touching-rotations)
- [Camera lifecycle](#camera-lifecycle)
- [Environment gotchas](#environment-gotchas)
- [Testing](#testing)
- [Known loose ends](#known-loose-ends)

---

## Repository layout

```
app/                 Next.js app router. page.tsx owns all session state.
components/
  wheelchair-simulation.tsx   R3F canvas, chase camera, telemetry
  tracks/polygon-track.tsx    data-driven scenery for any polygon
  track-editor.tsx            top-down SVG route editor
  head-movement-indicator.tsx Head panel — presentational; state is in page.tsx
  video-feed.tsx              annotated MJPEG view
  ui/                         only the 6 shadcn components actually used
lib/
  track.ts             track geometry — the centre of gravity of the project
  wheelchair-model.ts  motion model, deliberately headless
  track-storage.ts     localStorage persistence + JSON import/export
  backend.ts           backend URLs, one place (same-origin in production)
  use-head-tracking.ts backend polling — at page level, see below
backend/
  camera.py                    CameraTracker: camera ownership + capture loop
  marker_tracking.py           green-ball method, no Flask dependency
  face_tracking.py             markerless head-pose method, no Flask dependency
  models/                      MediaPipe model, downloaded on first run (gitignored)
  head_movement_detection.py   Flask server, --method selection, lifecycle
prototypes/          superseded experiments, nothing imports them
start.py             one-command launcher: setup, build, run, open browser
Start.command        double-click wrapper for start.py (macOS)
Start.bat            double-click wrapper for start.py (Windows)
Install.bat          double-click wrapper for install.ps1 (bypasses execution policy)
install.ps1          Windows first-time installer, face mode: Python, Node, .venv, build, model
out/                 static build of the frontend, served by the backend (gitignored)
```

## Architecture

Two halves. The **Next.js + React Three Fiber frontend** is the simulator and
route editor; the **Python/Flask + OpenCV backend** watches the head — a green
marker or the bare face, chosen at launch — and reports a direction over HTTP.
The frontend is fully usable without the backend — arrow keys drive.

### How it runs: one process in production, two in development

**Production (`start.py`).** The frontend is built with `output: "export"` into
`out/`, plain static files, and the Flask backend serves them at `/`, beside its
API. One process, one port (5001), no Node at runtime. This was chosen so a
clinician can start a session by double-clicking `Start`, without managing two
terminals. In this mode `lib/backend.ts` uses relative URLs (same origin).
`/<path:path>` serves the build; Werkzeug matches the explicit API routes
first. The backend's own check page moved from `/` to `/diagnostics`.

`start.py` is **standard library only**, because it runs on a bare system
Python before anything is installed. Each step is skipped when already done:

- **Python environment:** `.venv` is (re)installed only when the SHA-256 of
  `requirements.txt` changes (stamped in `.venv/.requirements.sha256`). It also
  removes `opencv-python` if an old environment has it (the `cv2` clash, below).
- **Node packages:** `npm ci`, not `npm install`, which rewrites the lockfile.
  It runs only when the `package-lock.json` hash changes.
- **Rebuild:** the frontend is rebuilt only when a source file is newer than
  `out/index.html`. Without Node, an existing `out/` is used as is, so a copy
  of the project shipped *with* `out/` needs no Node at all.
- **Startup:** it waits for `/status` (up to 180 s, which covers the first-run
  model download), warns if the camera did not open, then opens the browser. If
  a backend is already answering on the port, it just opens the browser, which
  makes a double double-click harmless.
- **Shutdown** needs no extra code: Ctrl-C and closing the window signal both
  processes, and if the launcher dies on its own, the backend's orphan watchdog
  releases the camera (verified with `kill -9` on the launcher).

**Windows installer (`install.ps1`).** For clinicians who have nothing
installed. Face mode only — marker mode needs no extra install, but its ball
setup is a person's job, not a script's. Every step checks before it
installs. An existing Python is reused only if it is **64-bit x86 and
3.9–3.12** (`$PyAccepted`, preferring 3.12, the version `requirements.txt` is
verified against): MediaPipe ships only 64-bit x86 Windows wheels for a
limited range of Python versions, so "whatever Python is newest" is the
likeliest way for the install to fail. With none, it installs **Python 3.12
x64** — x64 on ARM PCs too, where it runs emulated. Python comes from winget (`--scope user`, no admin) with a python.org
installer fallback; Node.js LTS from winget with a nodejs.org MSI fallback
(the only step that asks for admin), and only when `out/index.html` is
missing; an existing Node 18+ is used. An existing `.venv` is kept if its
Python passes the same check, and replaced otherwise. It then runs
`start.py --setup-only` *with the venv's Python*, so the requirements install
and build logic stays in one place, and pre-downloads the face model so the
first start does not wait on it. It is ASCII-only (Windows PowerShell 5.1 reads
BOM-less scripts in the legacy code page) and CRLF, and pipes native output
through `Out-Host` so it lands in `install.log` and not in function return
values.

**The heartbeat.** The page POSTs `/heartbeat` every 15 s. Since the backend now
also *serves* the app, the idle timeout would otherwise kill a session where
nobody polls, e.g. while drawing a route with head control off. Closing the tab
stops the heartbeat, so the camera still goes off by itself afterwards.

**Development.** Run the backend directly
(`.venv/bin/python backend/head_movement_detection.py --method face`) and
`npm run dev` for hot reload on :3000. `lib/backend.ts` then points at
`http://localhost:5001` (CORS is on for this). `NEXT_PUBLIC_BACKEND_URL`
overrides both modes, and `start.py` unsets it while building so a stray value
cannot bake an absolute URL into `out/`.

**Why not Docker:** Docker Desktop on macOS cannot reach the webcam at all, and
on Windows only with USB-passthrough workarounds. It would also be a larger
install than Python and Node together.

### Head tracking state lives at page level

`useHeadTracking` (polling) and the "driving" flag live in `app/page.tsx`, not
in the Head panel. Radix tabs **unmount** inactive content, so when they lived
in the panel, switching tabs silently stopped polling and dropped "driving",
which left the chair dead. The poll has a 1 s timeout and only applies the newest
response: a hung backend otherwise leaves the last command, e.g. "up", applied
indefinitely. A response with `cameraOk: false` is treated as `none` whatever
its `direction` says.

### `lib/track.ts` — track geometry

- **`TrackSpec`** is the serialisable track: `points` (closed polygon, the
  **centreline**, in metres), `width`, `cornerRadius`, `theme`, plus id/name.
- **`filletPolygon()`** rounds corners with true circular arcs and keeps
  straights dead straight. A Catmull-Rom spline was tried and rejected: it bows
  the straights, so a drawn square comes out as a blob — wrong when someone is
  recreating a real corridor. Radius is clamped per corner so adjacent fillets
  cannot overlap.
- **`Centerline`** resamples at uniform arc length (`SAMPLE_SPACING = 0.35 m`)
  and answers the per-frame query `nearest(x, z, hint)` →
  `{ index, s, lateral, tangent, point }`. Uses a ±30-sample window around the
  hint, with a full-scan fallback when the result lands on the window edge.
- **`buildRibbonGeometry()`** — road surface and kerbs as closed triangle strips.
- **`posesAlong()`** — evenly spaced `{ position, normal, heading, s }` for
  dashes and scenery. Returns `normal` so callers can push a prop out by its own
  size.
- **`footprintClearsPath()`** — samples an object's footprint and reports
  whether it clears the path edge. Guards against offset-curve folding.
- **`validateTrack()`** — errors (fewer than 3 points, duplicate points,
  self-intersection) vs warnings (hairpins, segments narrower than the path).

### `lib/wheelchair-model.ts` — motion

Free of React and Three.js **so it can be tested headlessly. Keep it that way.**

A kinematic unicycle: state is `(x, z, heading, speed)`. There is no rigid-body
physics — `@react-three/cannon` was dropped for the chair. A powered chair on a
flat floor is fully described by that state, and path-edge collision is answered
analytically from the centreline, which is cheaper, exact, and works for any
polygon.

Tuning, all SI: `ACCELERATION 0.55`, `BRAKING 0.9`, `COAST 0.3`,
`MAX_TURN_RATE 55°/s`, `REVERSE_FRACTION 0.35`, `OFF_TRACK_SPEED_FACTOR 0.45`,
`MAX_TIMESTEP 0.1`, `TURN_ASSIST_SPEED 0.35`, `TURN_ASSIST_MAX_FRACTION 0.5`,
`TURN_RAMP_START_FRACTION 0.25`, `TURN_RAMP_SECONDS 1.2`.

### `components/wheelchair-simulation.tsx` — rendering

Owns the canvas, the chase camera and telemetry. Chair state lives in a `useRef`,
not React state — it changes every frame. Telemetry is throttled to 10 Hz before
it reaches React. Camera modes: `chase` (damped, behind, aimed 4 m ahead),
`first` (1.2 m eye height), `overview` (top-down).

### `backend/` — gesture detection

Neither tracker module has a **Flask dependency**, so detection is testable
headlessly. **Keep it that way.**

**Method selection.** `head_movement_detection.py --method marker|face`
(or `GESTURE_METHOD`, flag wins) builds one tracker via
`create_tracker()`. Routes only touch the shared interface — `direction`,
`detected`, `calibrated`, `camera_ok`, `method`, plus `calibrate()`,
`status()` and `apply_settings()` — so each method owns its own settings
schema. `/head_direction` reports `method`, and the frontend adapts its copy and
hides "Set neutral position" in face mode. Defaults differ on purpose: the
backend script defaults to `marker`, so existing instructions and scripts keep
working; `start.py`, which is what end users run, defaults to `face`.

**`camera.py` — `CameraTracker`.** Everything in
[Camera lifecycle](#camera-lifecycle) lives here: main-thread open, backend
order, capture thread, idle-safe release. Subclasses implement only
`process(frame)`. A new method should subclass this, not copy it — the release
behaviour took real debugging.

The capture loop catches exceptions **per frame**. Before, one throwing frame
ended the thread and left the last direction frozen, so a held "up" kept
accelerating with nothing watching (reproduced; there is now a regression
test). A failing frame now drops to `none` and logs the traceback once.

**Marker method.** HSV segmentation → morphological open+close → largest
sufficiently-round blob wins. Commands come from **displacement relative to a
calibrated rest position**, never from fixed screen zones. Auto-calibrates after
15 stable frames.

**Face method — MediaPipe Face Landmarker** (Tasks API, `VIDEO` running mode,
which tracks between frames rather than re-detecting). It fits 478 landmarks
and reports a 4×4 facial transformation matrix; yaw/pitch/roll are read off its
rotated axes — no Euler decomposition, so no rotation-order convention to get
wrong. ~5.5 ms per 640×480 frame including the overlay, on an Apple-silicon
laptop.

- **Why MediaPipe and not OpenCV's YuNet — measured, not guessed.** The first
  version used `cv2.FaceDetectorYN` (5 landmarks) + `solvePnP` against a
  generic face. Rotating real face photos in-plane, YuNet's eye landmarks
  followed tilt at roughly **half** the true angle (±20° → ~±10°) and leaked it
  up to ~10° into pitch, so tilt-to-steer had to be disabled. On the same
  photos MediaPipe tracked tilt ~1:1 (a 25° tilt read 25.7°) with 1–3° pitch
  leakage, at similar speed. The cost is a heavy dependency (below).
- **Sign conventions were verified on real photos two independent ways**: a
  face normal built from MediaPipe's own 3D landmarks agreed in sign on every
  axis, and roll matched the measured eye-line angle in the image. Mirroring a
  photo flips yaw and roll and leaves pitch, as it should. MediaPipe's metric
  space is **y up, z toward the viewer** — the opposite of image axes on two
  axes, which is the trap if `pose_from_matrix()` is ever touched.
- **Why no calibration:** it measures **rotation relative to the camera**, not
  position, so it does not care where the user sits in frame. `calibrate()`
  exists only to re-zero for an off-axis camera, and `calibrated` is always
  true.
- **Thresholds in degrees** (yaw 18, roll 15, pitch 12), with **hysteresis**: an
  active command holds until the angle drops below 70 % of threshold, then the
  same 3-frame commit and 0.3 s lost-target grace as marker mode. Turning and
  tilting both steer; the one further past its threshold wins.
- **Largest face wins** (up to 2 are tracked), and faces under 8 % of frame
  width are ignored as background people.
- **Why not the old prototype:** `prototypes/face_direction_tracker.py` used a
  frontal-only LBP cascade, which loses the face mid-turn — exactly when a
  command matters.
- **The model is not committed.** Google states Apache-2.0 for the MediaPipe
  SDK but not for the model bundle, so `ensure_model()` downloads it on first
  use from Google's **versioned** URL, checks a pinned SHA-256, and writes it
  via a `.part` file so an interrupted download never leaves a truncated model.
  `FACE_MODEL=` overrides the path (e.g. for an offline machine).
- **The `cv2` package clash.** MediaPipe depends on `opencv-contrib-python`,
  which installs the same `cv2` module as `opencv-python`; with both installed
  the last one wins silently. Requirements therefore use
  `opencv-contrib-python>=4.8,<5` (a superset, so marker mode is unaffected),
  and the server warns at startup if both are present — an old `.venv` upgraded
  with `pip install -r` ends up exactly like that. Left alone, MediaPipe pulls
  contrib **5.x**, hence the explicit 4.x pin.
- **Old API is gone:** `mp.solutions.face_mesh`, which most tutorials use, no
  longer exists in mediapipe 1.x; only `mediapipe.tasks` does.

## Design decisions worth not undoing

**Steering holds speed.** Up/down change speed; left/right steer without
altering it. The detector emits one direction at a time (its classifier is an
if/elif chain), so a model needing simultaneous throttle and steering would be
undrivable.

**Neutral coasts to a stop — decided, do not latch speed.** On `none` the chair
slows at `COAST 0.3 m/s²` and stops; to keep moving the user keeps holding
"up" (or steering, which holds speed). Latching speed on neutral was considered
and rejected:

- **It is a dead-man's switch.** Moving needs a continuous, deliberate signal;
  anything else stops the chair. With latching, a "slow down" gesture that goes
  unrecognised leaves the chair accelerating or cruising — the dangerous
  failure. With coasting, it stops whenever the user stops asking to go.
- **Every tracking failure becomes a stop.** Lost face, bad lighting, a crashed
  or hung backend all surface as `none`. This is not hypothetical: two bugs
  fixed in this codebase (a capture thread dying with "up" frozen, and a hung
  backend leaving the last command applied) would each have been a runaway
  chair under latching.
- **It matches the default on real chairs**: spring-return joysticks stop when
  released. Latched-drive modes exist on some real controllers, but as opt-in
  options with their own stop arrangements — not something to train by default.
- **The cost is small.** Holding "up" needs only a slight chin lift: 12° to
  start, and above 70 % of that (~8.4°) to keep going. For users who tire,
  lower the `pitch` threshold rather than change this model.

**The stop is a gentle drift, deliberately.** `COAST` is a third of `BRAKING`:
from 0.8 m/s the chair takes ~2.7 s and ~1.1 m to stop. Raising it to stop
sooner was considered and rejected — an abrupt stop on every return to neutral
jolts the occupant, which is a hazard of its own. A quick stop is always
available on demand by nodding down (`BRAKING 0.9 m/s²`, ~0.36 m from
0.8 m/s).

**Turn assist.** Holding left/right creeps up to 0.35 m/s, capped at half the
session speed limit, and only when moving forwards — turning while reversing
steers the reverse. `up`/`down` are separate switch cases that never consult the
assist floor, so explicit commands always override it.

**Turn ramp.** A steer starts at 25 % of the yaw rate and reaches full rate
after 1.2 s of continuous steering in one direction. A change of direction or a
release restarts the ramp. Without it a quick flick, which lasts ~0.6–1 s once
the 3-frame commit, hysteresis and 200 ms poll are counted, swung the chair
30–55°, so small lane corrections were impossible. Now a 0.6 s flick turns ~13°
and a 1 s flick ~27°, while a held turn still reaches full rate for corners.
Lowering `MAX_TURN_RATE` instead was rejected because it would slow corners
just as much as it softened corrections.

**Frames are mirrored** (`cv2.flip(frame, 1)`). Raw webcam output is not
mirrored, so without this left/right are inverted — worse than useless here.

**Displacement, not screen zones.** The camera is never in the same place twice
and neutral head position varies per session.

**Never fabricate gesture input.** The head-movement indicator used to fall back
to random directions when the backend was unreachable, which would let a whole
training session run on noise while looking exactly like a working one. Now
`useHeadTracking` reports `none` whenever the backend is unreachable, times out
or has no camera, and the panel shows which, distinguishing "holding still"
from "marker/face not visible" — both produce no command but mean opposite
things to a trainee. The mock `/api/head-movement` route that did the same thing
has been deleted; do not reintroduce it.

**One thread owns the camera.** `/video_feed` serves the latest annotated frame,
so multiple viewers never fight for the device. An earlier version opened a
capture inside the request handler, so a page refresh fought the first viewer and
no direction was produced when nobody was watching.

## The heading/yaw convention — read before touching rotations

**Heading is not a Three.js Y-rotation.** Heading is measured clockwise from −Z
(`atan2(t.x, -t.z)`); `rotation.y` is counter-clockwise. Assigning one to the
other **mirrors the object about the Z axis**.

| heading | travels toward | `rotation.y = heading` faces |
|---|---|---|
| 0 | (0.000, −1.000) | (0.000, −1.000) ✓ |
| π/2 | (**1.000**, 0.000) | (**−1.000**, 0.000) ✗ |
| 0.70 | (**0.644**, −0.765) | (**−0.644**, −0.765) ✗ |

Always go through **`yawForHeading(heading)`** in `lib/track.ts`.

This bug shipped twice, because the symptom is deceptive. First on the rider: at
a quarter turn the chair drove toward +X while the model faced −X, i.e.
backwards into the chase camera — read as "the person doesn't turn". Then on all
7 scenery props, which were not swept after the first fix. The orientation error
is `2 × heading`, and a box is symmetric under 180° yaw, so on a rectangular
track's straights (0°/90°/180°/270°) walls looked **perfectly fine** and only
went broadside at corners — read as "random walls on the track".

**Fixing this convention anywhere means grepping for every
`rotation={[0, heading` and `rotation.y =` in the codebase.**

The flat-plane cases (centre dashes, start line) use
`rotation={[-Math.PI/2, 0, -pose.heading]}` — a different composition,
separately derived, and correct. Do not "unify" them without redoing the maths.

### Related: scenery placement must know prop size

`describeProp()` decides a prop's dimensions **once**, and those dimensions drive
both placement and geometry. This coupling is load-bearing. Previously size was
picked from `rand` while placement used a fixed offset, so an 8 m-wide building
was dropped 4 m from the centreline with half of it on the path. Placement now
offsets by the prop's own **lateral** half-extent (a wall is 0.08 m across even
though it is 3.6 m long, so corridors stay tight), and `footprintClearsPath()`
drops anything that still overlaps — which happens on corners tighter than the
offset, where the offset curve folds back through itself.

## Camera lifecycle

The backend releases the camera on every exit path. Three mechanisms, because no
single one is sufficient:

1. **Signal handlers** (`SIGINT`/`SIGTERM`/`SIGHUP`) — covers Ctrl-C and closing
   a terminal that owns the process in its foreground group.
2. **Orphan watchdog** — polls `getppid()`; exits when the launching process
   disappears. POSIX only: Windows has no reparenting, but it terminates
   console-attached processes itself.
3. **Idle timeout** (`IDLE_TIMEOUT`, default 120 s) — no client requests, no
   camera. The open app's `/heartbeat` every 15 s counts as a request, so this
   fires about two minutes after the browser tab is closed.

**The idle timeout is the real safety net**, because 1 and 2 both key off *how
the process was launched* and neither is airtight. A launcher that spawns the
server detached and immediately exits leaves no parent to notice dying and no
controlling terminal to send `SIGHUP`; `getppid()` already reads 1 by the time
the watchdog installs, so it disables itself. This was not theoretical — it is
exactly how a stale server was found holding the camera for 21 minutes.

Watching the controlling terminal directly was tried and **rejected**. Measured
on macOS: `/dev/tty` stays openable after the terminal dies, and `poll()` returns
`POLLNVAL` on ttys. `select()` + `read()` does detect the hangup (EOF), but
reading a tty from a background job raises `SIGTTIN` and suspends the server, and
it would swallow stdin. Not worth it.

Note `tracker.stop()` deliberately does **not** force-release the device if the
capture thread is still inside a blocking `read()` after the join timeout —
tearing a capture down under an in-flight read crashes the AVFoundation and MSMF
backends, and process exit closes the handle anyway.

Since `/video_feed` is one long-lived request, `frame_stream()` refreshes the
activity timestamp per frame; otherwise the idle watchdog would kill a server
that is actively streaming.

## Environment gotchas

Each of these cost real debugging time.

1. **Port 5000 is taken by macOS AirPlay Receiver.** Every endpoint returned
   `403 Forbidden` with `Server: AirTunes/…`. The backend defaults to **5001**
   (`start.py --port` or `PORT=` to override). The served build uses its own
   origin, so any port just works; under `npm run dev` the frontend targets 5001
   unless `NEXT_PUBLIC_BACKEND_URL` says otherwise — inlined at build time, so a
   change needs a dev-server restart.
2. **OpenCV cannot request camera permission from a worker thread** on macOS
   ("can not spin main run loop from other thread"). `open_camera()` must be
   called on the **main** thread; only the read loop is threaded. Opening it in
   the thread produced `cameraOk: false`.
3. **OpenCV must stay on 4.x, and be the contrib build** — pinned
   `opencv-contrib-python>=4.8,<5`. Never add `opencv-python` alongside it; see
   the face method notes for why.
4. **The original requirements pins would not install on Python 3.12** (numpy
   1.21.2, opencv 4.5.3.56 predate it). Replaced with ranges, verified against
   Flask 3.1.3 / flask-cors 6.0.5 / opencv 4.13.0.92 / numpy 2.5.1, and later
   opencv-contrib 4.14.0.94 / mediapipe 1.2.3 / numpy 2.5.5.
5. **Windows is reasoned about, not tested** — no Windows machine available. The
   camera-backend order (DirectShow → MSMF → default) addresses the known MSMF
   slowness but is unverified. The startup log (`Camera opened via …`) names the
   backend actually used.

## Testing

There are two committed test suites:

```bash
.venv/bin/python backend/test_marker_smoke.py    # 32 checks, no camera, no Flask
.venv/bin/python backend/test_face_smoke.py      # 70 checks, no camera, no faces
```

`test_face_smoke.py` swaps MediaPipe for a stub that reports the transformation
matrix for a **known** pose, so every check knows the true angle: matrix → angle
conversion, classification and hysteresis, turn/tilt/nod gestures, lost-face
grace, largest-face selection, re-centring, settings clamping, the model
download's checksum and partial-file handling (offline, via `file://`), the
capture loop surviving a throwing frame (with the held command dropped), and
`--method`/`GESTURE_METHOD` selection. It also loads the real model (downloading
it on first run) to confirm it finds no face in blank or noisy frames.

What it **cannot** prove is that the stub's convention matches MediaPipe's real
output — the stub is built in the convention `pose_from_matrix()` assumes. That
was checked on real photos (see the face method notes) and should be re-checked
after any MediaPipe upgrade.

`test_marker_smoke.py` drives `MarkerTracker.process()` with synthetic frames —
calibration, all four gestures, the mirroring sense on both axes, dead-zone boundaries,
hysteresis, blob rejection (red ball, speck, non-circular bar, smaller decoy),
lost-marker grace, a retuned HSV window, and a noisy background. It derives its
thresholds from the module constants, so retuning them moves the expectations
automatically.

**There is still no test runner and no frontend tests.** Adding one (vitest for
TS, pytest for Python) remains the single highest-value follow-up. The rest of
the verification below was done with throwaway scripts that were never
committed.

What those scripts covered, if they need rebuilding:

- **Geometry (40 checks)** — fillet containment, straights staying straight,
  sample uniformity, tangent/normal orthogonality, `nearest()` sign convention,
  hinted search agreeing with full scan at every sample, stale-hint recovery,
  monotonic arc length, self-intersection rejection.
- **Drive model (54 checks)** — speed caps, framerate independence across
  30/60/144 fps, speed-dependent yaw limiting, turn-in-place, off-path penalty,
  wrong-way detection, stalled-frame clamping, autopilot completing laps on all
  builtins, the yaw convention, every turn-assist behaviour.
- **Marker tracking (40 checks)** — blob localisation, rejection of a red ball /
  a speck / a non-circular green bar, largest-blob-wins with a decoy, dead-zone
  and dominant-axis classification, auto and manual calibration, all four
  gestures, mirroring sense on both axes, hysteresis, lost-marker fallback,
  noisy background, custom HSV window.
- **Scenery (12 checks)** — reconstructs each prop's true rectangular footprint
  in world space and measures closest approach to the centreline, over the three
  builtins plus five deliberately awkward polygons (3×3 m loop, 1.5 m slot, two
  concave L-shapes, hairpin zigzag), plus a control proving the guard is not
  vacuous.
- **Camera lifecycle** — each of `SIGHUP`/`SIGTERM`/`SIGINT` releasing the
  device, the orphan watchdog firing when a parent that outlives startup dies,
  the idle timeout firing, and an active 14 s video stream *not* being killed by
  a 6 s idle timeout.
- **Dead zone (11 checks)** — thresholds either side of the new boundary, custom
  zones overriding defaults, clamping, stale-command clearing on resize, and the
  drawn overlay following the instance value rather than the module constant.

Two test-writing traps hit repeatedly: accelerating in a straight line on a
**curved** track drives off the path, and the off-track penalty then caps speed
at `0.45 × cap` — which looks like a broken speed cap. Use a straight section of
the Corridor Loop for speed tests. The same confound produced a bogus "steering
is mirrored" failure.

Standing verification:

```bash
npx tsc --noEmit      # clean under strict
npx next build        # clean; writes the static build to out/
```

The launcher was verified by hand on macOS, with `--camera 99` so no real camera
opens: a first run from nothing (creates `.venv`, `npm ci`, builds, serves), a
second run (≈1 s, all steps skipped), a rebuild after a source edit, a second
launch while running (just reopens the browser), Ctrl-C (both processes exit,
port freed), and `kill -9` of the launcher (orphan watchdog releases the
camera). Also checked: every route, a 404, and path-traversal attempts on the
static route.

## Known loose ends

- **No test runner, and no frontend tests** (above). Highest-value next step.
  `backend/test_marker_smoke.py` is a plain script with its own `check()`
  helper; folding it into pytest would be the natural first move.
- **`venv/` history.** The Windows virtualenv is no longer tracked, but it is
  still in git history, which is why `.git` is ~58 MB. Shrinking that needs a
  history rewrite (`git filter-repo`), which breaks every existing clone — a
  deliberate decision for whoever owns the remote, not a cleanup task.
- **Windows untested** (above).
- **Face mode is untested on a live webcam in this repo's history** — verified
  against synthetic poses and still photos only. Thresholds may want retuning
  after real sessions.
- **MediaPipe on Windows is unchecked**, on top of Windows being untested
  generally.
- **The launcher is verified on macOS only** (first run from nothing, second
  run, double launch, Ctrl-C, `kill -9` of the launcher). `Start.bat` and the
  Windows paths in `start.py` (`.venv\Scripts\python.exe`, `npm.cmd`) are
  untested, as is `install.ps1` (never executed; written for Windows
  PowerShell 5.1).
- **No zero-install package yet.** Python, plus Node for the first build, must
  be installed. A packaged app (PyInstaller bundle of backend + `out/`) would
  remove that, at the cost of MediaPipe bundling work and code signing so
  macOS/Windows do not warn about an unsigned app.
- **Dead zone has no UI** (nor do face-mode thresholds). Tuning is a `curl` to
  `POST /settings`. A slider in the Head panel would be a natural addition.
