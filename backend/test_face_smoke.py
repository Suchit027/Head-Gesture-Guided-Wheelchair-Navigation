"""
Headless smoke tests for the markerless (face) tracker.

No camera, no Flask server and no face images. A stub detector stands in for
MediaPipe and reports the transformation matrix (and a face box) for a known
head pose, so every check knows the true angle it should see. The real
MediaPipe model is loaded too — downloaded on first run — but only to confirm it
loads and does not hallucinate faces.

What the stub cannot prove is that the sign conventions match MediaPipe's real
output; the stub is built in the same convention pose_from_matrix assumes. That
was verified separately against real photos (see DEVELOPER.md).

    .venv/bin/python backend/test_face_smoke.py

Thresholds are taken from the module constants, so retuning them moves the
expectations automatically.
"""

import hashlib
import math
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cv2
import numpy as np

from face_tracking import (
    LOST_FACE_GRACE_SECONDS,
    MAX_THRESHOLD,
    MIN_FACE_FRACTION,
    PITCH_THRESHOLD,
    RELEASE_FRACTION,
    ROLL_THRESHOLD,
    STABLE_FRAMES,
    YAW_THRESHOLD,
    Face,
    FaceTracker,
    classify,
    ensure_model,
    gesture_ratios,
    pose_from_matrix,
)

WIDTH, HEIGHT = 640, 480

checks = 0
failures = []


def check(condition, label):
    global checks
    checks += 1
    if not condition:
        failures.append(label)
    print(f"  {'ok  ' if condition else 'FAIL'}  {label}")


def rotation(yaw, pitch, roll):
    """Head rotation in image-style axes (x right, y down, z away from the
    camera): yaw>0 nose image-right, pitch>0 nose up, roll>0 image-right eye
    lower."""
    y, p, r = (math.radians(a) for a in (yaw, pitch, roll))
    ry = np.array([[math.cos(y), 0, -math.sin(y)], [0, 1, 0], [math.sin(y), 0, math.cos(y)]])
    # Image y points down, so "nose up" is a negative rotation about x.
    rx = np.array([[1, 0, 0], [0, math.cos(-p), -math.sin(-p)], [0, math.sin(-p), math.cos(-p)]])
    rz = np.array([[math.cos(r), -math.sin(r), 0], [math.sin(r), math.cos(r), 0], [0, 0, 1]])
    return ry @ rx @ rz


# Image axes -> MediaPipe's metric axes (x right, y up, z toward the viewer).
FLIP_YZ = np.diag([1.0, -1.0, -1.0])


def mediapipe_matrix(yaw, pitch, roll, distance=600.0):
    """The 4x4 facial transformation matrix MediaPipe reports for this pose."""
    matrix = np.eye(4)
    matrix[:3, :3] = FLIP_YZ @ rotation(yaw, pitch, roll) @ FLIP_YZ
    matrix[:3, 3] = (0.0, 0.0, -distance)
    return matrix


def face_at(yaw, pitch, roll, distance, offset, width):
    """A Face as MediaPipeFaces would return it. A face ~150 mm wide at
    `distance` mm, with focal length = frame width."""
    box_w = 150.0 * width / distance
    cx, cy = width / 2 + offset[0], HEIGHT / 2 + offset[1]
    box = (cx - box_w / 2, cy - box_w * 0.6, box_w, box_w * 1.2)
    points = np.array([
        (cx - box_w * 0.3, cy - box_w * 0.15), (cx + box_w * 0.3, cy - box_w * 0.15),
        (cx, cy), (cx - box_w * 0.2, cy + box_w * 0.25), (cx + box_w * 0.2, cy + box_w * 0.25),
    ])
    return Face(box=box, points=points, matrix=mediapipe_matrix(yaw, pitch, roll, distance))


class StubDetector:
    """Quacks like MediaPipeFaces: detect(frame) -> list of Face."""

    def __init__(self):
        self.faces = []   # list of (yaw, pitch, roll, distance, offset)

    def detect(self, frame):
        width = frame.shape[1]
        return [face_at(*f, width) for f in self.faces]


def stub_tracker():
    stub = StubDetector()
    return FaceTracker(detector=stub), stub


def show(stub, yaw=0.0, pitch=0.0, roll=0.0, distance=600.0, offset=(0.0, 0.0)):
    stub.faces = [(yaw, pitch, roll, distance, offset)]


FRAME = np.zeros((HEIGHT, WIDTH, 3), np.uint8)


def feed(tracker, count=STABLE_FRAMES + 3):
    out = None
    for _ in range(count):
        out = tracker.process(FRAME)
    return out


def near(a, b, tol=1.0):
    return abs(a - b) <= tol


print("Pose from MediaPipe's matrix")
# Single-axis poses come back exactly. Combined ones agree to within a fraction
# of a degree: roll is the eye line's angle in the image plane, not an Euler
# roll, and the two differ slightly once the head is also turned and nodded.
for pose in [(0, 0, 0), (20, 0, 0), (-20, 0, 0), (0, 15, 0), (0, -15, 0),
             (0, 0, 15), (0, 0, -15), (12, -8, 5)]:
    est = pose_from_matrix(mediapipe_matrix(*pose))
    tolerance = 0.01 if sum(1 for a in pose if a) <= 1 else 0.5
    check(all(near(e, p, tolerance) for e, p in zip(est, pose)),
          f"recovers yaw/pitch/roll {pose} (got {tuple(round(e, 1) for e in est)})")
check(all(near(e, 0, 1e-9) for e in pose_from_matrix(np.eye(4))),
      "the identity matrix (facing the camera) is neutral")

print("Classification")
check(classify(0, 0) == "none", "dead centre is none")
check(classify(1.2, 0.3) == "right", "past the yaw threshold is right")
check(classify(-1.2, 0.3) == "left", "negative yaw is left")
check(classify(0.3, 1.2) == "up", "positive pitch is up")
check(classify(0.3, -1.2) == "down", "negative pitch is down")
check(classify(1.5, 1.2) == "right", "the dominant axis wins")
check(classify(0.9, 0.0) == "none", "just inside the threshold is none")
held = (1 + RELEASE_FRACTION) / 2
check(classify(held, 0, current="right") == "right",
      f"an active direction is held above {RELEASE_FRACTION:.0%} of threshold")
check(classify(held, 0, current="none") == "none",
      "but the same strength does not start a new command")
check(classify(RELEASE_FRACTION * 0.9, 0, current="right") == "none",
      "and it releases below the release fraction")

h, _ = gesture_ratios(0, 0, ROLL_THRESHOLD * 1.3, YAW_THRESHOLD, PITCH_THRESHOLD, ROLL_THRESHOLD)
check(h > 1, "a tilt past its threshold steers, by default")
h, _ = gesture_ratios(-YAW_THRESHOLD * 2, 0, ROLL_THRESHOLD * 1.2,
                      YAW_THRESHOLD, PITCH_THRESHOLD, ROLL_THRESHOLD)
check(h < -1, "the axis further past its threshold sets the sign")
h, _ = gesture_ratios(0, 0, 40, YAW_THRESHOLD, PITCH_THRESHOLD, 0)
check(h == 0, "roll set to 0 is disabled, so a pure tilt does not steer")

print("Tracker: no calibration needed")
t, stub = stub_tracker()
check(t.calibrated, "reports calibrated before any calibration")
show(stub)
feed(t)
check(t.detected and t.direction == "none", "facing the camera is neutral, immediately")

over_yaw = YAW_THRESHOLD * 1.4
over_pitch = PITCH_THRESHOLD * 1.5
for label, pose, expected in [
    ("turning right", dict(yaw=over_yaw), "right"),
    ("turning left", dict(yaw=-over_yaw), "left"),
    ("chin up", dict(pitch=over_pitch), "up"),
    ("chin down", dict(pitch=-over_pitch), "down"),
    ("tilting right", dict(roll=ROLL_THRESHOLD * 1.4), "right"),
    ("tilting left", dict(roll=-ROLL_THRESHOLD * 1.4), "left"),
]:
    t, stub = stub_tracker()
    show(stub)
    feed(t)
    show(stub, **pose)
    feed(t)
    check(t.direction == expected, f"{label} reads as {expected}")

print("Tracker: stability and hysteresis")
t, stub = stub_tracker()
show(stub)
feed(t)
show(stub, yaw=over_yaw * 2)
t.process(FRAME)
check(t.direction == "none", "one agreeing frame does not commit a new direction")
feed(t, STABLE_FRAMES)
check(t.direction == "right", f"{STABLE_FRAMES} agreeing frames commit it")
show(stub, yaw=YAW_THRESHOLD * (1 + RELEASE_FRACTION) / 2)
feed(t, 10)
check(t.direction == "right", "easing back inside the threshold holds the command")
show(stub, yaw=YAW_THRESHOLD * RELEASE_FRACTION * 0.5)
feed(t, 10)
check(t.direction == "none", "returning towards centre releases it")

print("Tracker: lost face")
t, stub = stub_tracker()
show(stub, yaw=over_yaw)
feed(t)
stub.faces = []
t.process(FRAME)
check(t.direction == "right", "a single dropped frame does not stop the chair")
check(not t.detected, "but the face reads as not detected immediately")
time.sleep(LOST_FACE_GRACE_SECONDS + 0.05)
t.process(FRAME)
check(t.direction == "none", f"after {LOST_FACE_GRACE_SECONDS}s grace the command clears")

print("Tracker: several faces")
t, stub = stub_tracker()
stub.faces = [(over_yaw, 0, 0, 500.0, (0, 0)), (-over_yaw, 0, 0, 1500.0, (200, 0))]
feed(t)
check(t.direction == "right", "the largest (nearest) face wins over a smaller one")
# The stub's box is 150 mm x focal (= frame width) / distance wide, so a face
# beyond 150 mm / MIN_FACE_FRACTION is under the minimum. Use twice that.
far = 2 * 150.0 / MIN_FACE_FRACTION
stub.faces = [(0, 0, 0, far, (0, 0))]
time.sleep(LOST_FACE_GRACE_SECONDS + 0.05)
feed(t)
check(not t.detected, "a tiny background face is ignored")

print("Tracker: optional re-centring")
t, stub = stub_tracker()
check(not t.calibrate(), "re-centring refuses with no face visible")
show(stub, yaw=over_yaw)
feed(t, 20)
check(t.direction == "right", "a camera off to one side reads as a turn")
check(t.calibrate() and t.recentred, "re-centring succeeds with a face visible")
feed(t)
check(t.direction == "none", "after re-centring, that pose is neutral")
show(stub, yaw=over_yaw * 2.2)
feed(t)
check(t.direction == "right", "and turns are measured from it")
t.reset_calibration()
show(stub)
feed(t, 20)
check(not t.recentred and t.direction == "none", "reset returns to camera-relative")

print("Settings")
t, stub = stub_tracker()
t.apply_settings({"thresholds": {"yaw": 1000, "pitch": 0.5, "roll": 8}})
check(t.yaw_threshold == MAX_THRESHOLD, "an oversized threshold is clamped")
check(t.pitch_threshold > 0.5, "a tiny threshold is clamped up, not accepted")
check(t.roll_threshold == 8, "roll can be enabled")
t.apply_settings({"thresholds": {"pitch": 0}})
check(t.pitch_threshold == 0 and t.yaw_threshold == MAX_THRESHOLD,
      "0 disables an axis, and unspecified axes are left alone")
show(stub, pitch=40)
feed(t)
check(t.direction == "none", "a disabled axis issues no command")

print("Model download")
with tempfile.TemporaryDirectory() as tmp:
    source = os.path.join(tmp, "source.task")
    with open(source, "wb") as handle:
        handle.write(b"pretend model")
    url = "file://" + source
    good = hashlib.sha256(b"pretend model").hexdigest()

    target = os.path.join(tmp, "cache", "model.task")
    try:
        ensure_model(target, url, "0" * 64)
        check(False, "a checksum mismatch is refused")
    except RuntimeError:
        check(True, "a checksum mismatch is refused")
    check(not os.path.exists(target) and not os.path.exists(target + ".part"),
          "and leaves no file behind, partial or otherwise")

    check(ensure_model(target, url, good) == target and os.path.isfile(target),
          "a matching download is cached at the target path")
    os.remove(source)
    check(ensure_model(target, url, good) == target,
          "a cached model is reused without downloading again")

    try:
        ensure_model(os.path.join(tmp, "other.task"), url, good)
        check(False, "a failed download raises with instructions")
    except RuntimeError as exc:
        check("curl" in str(exc), "a failed download raises with instructions")

print("Real MediaPipe model")
try:
    import mediapipe  # noqa: F401
except ImportError:
    mediapipe = None
    print("  skip  mediapipe is not installed")
if mediapipe is not None:
    try:
        real = FaceTracker()
        check(True, "the model loads (downloaded on first run)")
    except Exception as exc:  # noqa: BLE001 - report any load failure as a check
        real = None
        check(False, f"the model loads ({exc})")
    if real is not None:
        real.process(np.zeros((HEIGHT, WIDTH, 3), np.uint8))
        check(not real.detected and real.direction == "none", "no face in a blank frame")
        rng = np.random.default_rng(0)
        noisy = rng.integers(0, 255, (HEIGHT, WIDTH, 3), dtype=np.uint8)
        annotated = real.process(noisy)
        check(not real.detected, "no face hallucinated in noise")
        check(annotated.shape == (HEIGHT, WIDTH, 3), "process() returns a same-size BGR frame")
        check(real.frame_size == (WIDTH, HEIGHT), "frame_size is (width, height)")
        check(real.stop(), "stop() succeeds without a camera")
        check(real._detector is None, "and closes the landmarker")

print("Capture loop survives a failing frame")
from camera import CameraTracker  # noqa: E402


class _FakeCapture:
    def read(self):
        return True, np.zeros((HEIGHT, WIDTH, 3), np.uint8)

    def release(self):
        pass


class _FailsAfterGesture(CameraTracker):
    """Reports a held "up", then every frame throws — the case where the old
    loop died and left "up" frozen, so the chair kept accelerating."""
    frames = 0

    def process(self, frame):
        self.frames += 1
        if self.frames <= 3:
            self.direction, self.detected = "up", True
            return frame
        raise RuntimeError("simulated detector failure (expected in this test)")


flaky = _FailsAfterGesture()
flaky._capture = _FakeCapture()
flaky.camera_ok = True
flaky.start()
time.sleep(0.3)
check(flaky._thread.is_alive(), "the capture thread keeps running after a frame throws")
check(flaky.direction == "none" and not flaky.detected,
      "and drops the held command instead of freezing it")
flaky.stop()

print("Launch selection")
os.environ.pop("GESTURE_METHOD", None)
import head_movement_detection as server  # noqa: E402

check(server.parse_args([]).method == "marker", "marker is the default method")
check(server.parse_args(["--method", "face"]).method == "face", "--method face selects face")
os.environ["GESTURE_METHOD"] = "face"
check(server.parse_args([]).method == "face", "GESTURE_METHOD=face selects face")
check(server.parse_args(["--method", "marker"]).method == "marker",
      "the flag overrides the environment")
os.environ.pop("GESTURE_METHOD")
if mediapipe is not None:
    check(server.create_tracker("face").method == "face", "create_tracker builds a FaceTracker")
check(server.create_tracker("marker").method == "marker", "create_tracker builds a MarkerTracker")

print()
if failures:
    print(f"{len(failures)}/{checks} checks FAILED")
    sys.exit(1)
print(f"{checks}/{checks} checks passed")
