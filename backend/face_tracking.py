"""
Markerless head gesture tracking — no green ball.

Pipeline, per frame:

1. **MediaPipe Face Landmarker** (Tasks API, VIDEO mode) finds the face and
   fits 478 3D landmarks, then solves the head's rigid pose against its own
   canonical face model and reports it as a 4x4 transformation matrix.
2. The **yaw** (turn), **pitch** (nod) and **roll** (tilt ear to shoulder) are
   read off that matrix's rotated axes.
3. Those **angles** are thresholded into left / right / up / down / none.

MediaPipe replaced an earlier OpenCV YuNet + solvePnP pipeline. Measured on the
same rotated face photos, YuNet's 5 landmarks followed in-plane tilt at only
about half the true angle (±20° read as ~±10°) and leaked it several degrees
into pitch; MediaPipe tracked tilt ~1:1 with 1-3° of pitch leakage, at the same
~3 ms per frame. That made tilt usable as a steering gesture, which matters
because some users find tilting far easier than turning.

Why no calibration step: the marker tracker measures *position*, and position
depends on where the camera and the person happen to be, so it needs a rest
point recorded every session. This tracker measures *rotation relative to the
camera*, and "facing the screen" is close to 0° for everyone regardless of
where they sit in the frame. An optional /calibrate re-zeroes the angles for an
unusual setup (a camera off to one side), but nothing requires it.

Left/right accepts either turning the head (yaw) or tilting it (roll),
whichever is further past its own threshold. Either can be disabled with a
threshold of 0 for a user who only wants one.

No Flask dependency, so the logic is testable headlessly.
"""

import hashlib
import math
import os
import ssl
import time
import urllib.request
from collections import namedtuple

import cv2
import numpy as np

from camera import CameraTracker

# Not committed to the repository: Google publishes the MediaPipe SDK under
# Apache-2.0 but does not state a licence for the model bundle itself, so it is
# fetched from Google's own distribution on first use and cached here (the
# directory is gitignored). The versioned URL keeps the hash below valid.
MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task"
)
MODEL_SHA256 = "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"
MODEL_PATH = os.environ.get(
    "FACE_MODEL",
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "models", "face_landmarker.task"
    ),
)

# Faces narrower than this fraction of the frame are ignored — they are people
# walking past in the background, not the user sitting at the camera.
MIN_FACE_FRACTION = 0.08

# Up to this many faces are found per frame so the largest can be chosen.
MAX_FACES = 2

# Head rotation, in degrees, needed to issue a command. These play the part the
# yellow dead-zone box plays in marker mode: bigger is calmer but harder work
# for someone with limited neck movement. Pitch is the smallest because
# up/down neck movement is usually the most restricted. All tunable at runtime
# via POST /settings; 0 disables that axis.
YAW_THRESHOLD = 18.0
PITCH_THRESHOLD = 12.0
ROLL_THRESHOLD = 15.0

MIN_THRESHOLD = 3.0
MAX_THRESHOLD = 60.0

# Once a direction is active, it is held until the angle falls back below this
# fraction of its threshold. Without it a head held right at the threshold
# flickers the command on and off with every frame of landmark noise.
RELEASE_FRACTION = 0.7

# Consecutive agreeing frames before a new direction is committed.
STABLE_FRAMES = 3

# Weight of each new observation in the angle smoother.
SMOOTHING = 0.5

# Face must be missing this long before the direction falls back to "none".
LOST_FACE_GRACE_SECONDS = 0.3

# Face-mesh indices drawn on the overlay: outer eye corners (image-left, then
# image-right, for an upright face), nose tip, mouth corners.
KEY_LANDMARKS = (33, 263, 1, 61, 291)

#: One detected face: box (x, y, w, h) and key points (5x2), both in frame
#: pixels, and MediaPipe's 4x4 facial transformation matrix.
Face = namedtuple("Face", "box points matrix")


def _ssl_context():
    """
    Verify HTTPS against certifi's CA bundle when available.

    Python from the python.org macOS installer has no CA certificates until
    its "Install Certificates" step is run, so a plain urlopen fails with
    CERTIFICATE_VERIFY_FAILED on a fresh machine. certifi is already installed
    as a MediaPipe dependency. The download is also checked against a pinned
    SHA-256, so this is about the download working, not about trusting it.
    """
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def ensure_model(path=MODEL_PATH, url=MODEL_URL, sha256=MODEL_SHA256):
    """
    Return a path to the landmarker model, downloading it on first use.

    Downloads to a temporary name and renames only after the hash matches, so
    an interrupted download can never leave a truncated model in place.
    """
    if os.path.isfile(path):
        return path

    os.makedirs(os.path.dirname(path), exist_ok=True)
    partial = path + ".part"
    print(f"Downloading the MediaPipe face model (3.7 MB, once) to {path} ...")
    try:
        with urllib.request.urlopen(url, timeout=60, context=_ssl_context()) as response:
            data = response.read()
    except OSError as exc:
        raise RuntimeError(
            f"Could not download the face model ({exc}). Download it manually:\n"
            f"  curl -L -o {path} {url}"
        ) from exc

    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        raise RuntimeError(
            f"Downloaded face model has the wrong checksum ({digest}); refusing "
            f"to use it. Expected {sha256} from {url}."
        )

    with open(partial, "wb") as handle:
        handle.write(data)
    os.replace(partial, path)
    return path


def pose_from_matrix(matrix):
    """
    Head rotation from MediaPipe's facial transformation matrix.

    Returns (yaw, pitch, roll) in degrees:

    - yaw   > 0  nose points toward image-right
    - pitch > 0  nose points up (chin raised)
    - roll  > 0  head tilted toward image-right (image-right eye lower)

    With a mirrored frame, image-right is the user's own right.

    MediaPipe's metric space is x right, y *up*, z toward the viewer, and its
    canonical face looks down +z. The angles are read off the rotated face axes
    rather than from an Euler decomposition, so there is no rotation-order
    convention to get wrong. These signs were checked against real photos two
    independent ways — a face normal built from the 3D landmarks, and the
    measured eye-line angle in the image — not just derived.
    """
    rotation = np.asarray(matrix, dtype=np.float64)[:3, :3]
    fx, fy, fz = rotation[:, 2]   # where the face points
    ex, ey, _ = rotation[:, 0]    # image-left eye toward image-right eye

    yaw = math.degrees(math.atan2(fx, fz))
    pitch = math.degrees(math.atan2(fy, math.hypot(fx, fz)))
    roll = math.degrees(math.atan2(-ey, ex))
    return yaw, pitch, roll


def _axis_ratio(angle, threshold):
    """Angle as a multiple of its threshold; 0 when the axis is disabled."""
    return angle / threshold if threshold > 0 else 0.0


def gesture_ratios(yaw, pitch, roll, yaw_t, pitch_t, roll_t):
    """
    Collapse the pose into one horizontal and one vertical command strength,
    each a signed multiple of its threshold: |h| >= 1 means past it.

    Horizontal takes whichever of yaw and roll is further past its own
    threshold, so either turning or tilting steers.
    """
    from_yaw = _axis_ratio(yaw, yaw_t)
    from_roll = _axis_ratio(roll, roll_t)
    horizontal = from_yaw if abs(from_yaw) >= abs(from_roll) else from_roll
    vertical = _axis_ratio(pitch, pitch_t)
    return horizontal, vertical


def classify(horizontal, vertical, current="none", release=RELEASE_FRACTION):
    """
    Turn command strengths into a direction.

    Only one direction is ever returned, and the dominant axis wins, for the
    same reason as in marker mode: steering holds speed in the wheelchair model,
    so one command at a time is all it needs.

    The direction already active only has to stay above `release`; a new one has
    to clear 1.0. That hysteresis is what stops a held gesture from flickering.
    """
    if abs(horizontal) >= abs(vertical):
        candidate = "right" if horizontal > 0 else "left"
        strength = abs(horizontal)
    else:
        candidate = "up" if vertical > 0 else "down"
        strength = abs(vertical)

    limit = release if candidate == current else 1.0
    return candidate if strength >= limit else "none"


def _clamp_threshold(value):
    """0 (or less) disables an axis; anything else is clamped to a usable range."""
    value = float(value)
    if value <= 0:
        return 0.0
    return min(MAX_THRESHOLD, max(MIN_THRESHOLD, value))


class MediaPipeFaces:
    """
    Thin adapter over MediaPipe's FaceLandmarker returning Face tuples.

    VIDEO running mode tracks the face between frames instead of re-detecting
    it every time, which is both faster and steadier than IMAGE mode, but it
    requires strictly increasing timestamps — hence the bump below.
    """

    def __init__(self, model_path=MODEL_PATH):
        # Imported here so that marker mode, and the headless tests, never pay
        # for loading MediaPipe.
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        self._mp = mp
        options = vision.FaceLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=ensure_model(model_path)),
            running_mode=vision.RunningMode.VIDEO,
            num_faces=MAX_FACES,
            output_facial_transformation_matrixes=True,
        )
        self._landmarker = vision.FaceLandmarker.create_from_options(options)
        self._last_timestamp = -1

    def detect(self, frame_bgr):
        height, width = frame_bgr.shape[:2]
        timestamp = max(int(time.monotonic() * 1000), self._last_timestamp + 1)
        self._last_timestamp = timestamp

        image = self._mp.Image(
            image_format=self._mp.ImageFormat.SRGB,
            data=cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB),
        )
        result = self._landmarker.detect_for_video(image, timestamp)

        faces = []
        for landmarks, matrix in zip(
            result.face_landmarks, result.facial_transformation_matrixes
        ):
            xy = np.array([(p.x * width, p.y * height) for p in landmarks])
            (x0, y0), (x1, y1) = xy.min(axis=0), xy.max(axis=0)
            faces.append(Face(
                box=(x0, y0, x1 - x0, y1 - y0),
                points=xy[list(KEY_LANDMARKS)],
                matrix=np.asarray(matrix),
            ))
        return faces

    def close(self):
        self._landmarker.close()


class FaceTracker(CameraTracker):
    """Derives commands from head rotation, with no marker and no calibration."""

    method = "face"
    describes = "face (markerless, MediaPipe)"

    def __init__(self, camera_index=0, mirror=True, detector=None, model_path=MODEL_PATH):
        super().__init__(camera_index=camera_index, mirror=mirror)

        # Injectable so tests can drive the state machine with known poses.
        self._detector = detector if detector is not None else MediaPipeFaces(model_path)

        self.yaw_threshold = YAW_THRESHOLD
        self.pitch_threshold = PITCH_THRESHOLD
        self.roll_threshold = ROLL_THRESHOLD

        # Neutral pose. Zero means "facing the camera", which is right without
        # any calibration; /calibrate may move it for an unusual setup.
        self.offset = (0.0, 0.0, 0.0)
        self.recentred = False

        # Nothing has to be calibrated before commands flow.
        self.calibrated = True

        self.pose = None        # smoothed (yaw, pitch, roll), offset removed
        self.face_box = None    # (x, y, w, h) in frame pixels
        self.landmarks = None   # key points, 5x2 in frame pixels
        self.strength = (0.0, 0.0)

        self._raw_pose = None   # smoothed, offset *not* removed
        self._candidate = "none"
        self._candidate_count = 0
        self._last_seen = 0.0

    def stop(self, timeout=2.0):
        """Release the camera, then the landmarker — but only once the capture
        thread is known to be out of detect(), or it would be freed mid-call."""
        stopped = super().stop(timeout)
        if stopped and hasattr(self._detector, "close"):
            self._detector.close()
            self._detector = None
        return stopped

    # -- calibration and settings -----------------------------------------

    def calibrate(self):
        """
        Optional: treat the current head pose as neutral.

        Only useful when the camera is well off to one side, so that looking at
        the screen is not looking at the camera.
        """
        # Snapshot first: this runs on a request thread while process() runs
        # on the capture thread and may set _raw_pose to None at any moment.
        raw = self._raw_pose
        if raw is None or not self.detected:
            return False
        self.offset = tuple(raw)
        self.recentred = True
        self._reset_command()
        return True

    def reset_calibration(self):
        self.offset = (0.0, 0.0, 0.0)
        self.recentred = False
        self._reset_command()

    def set_thresholds(self, yaw=None, pitch=None, roll=None):
        if yaw is not None:
            self.yaw_threshold = _clamp_threshold(yaw)
        if pitch is not None:
            self.pitch_threshold = _clamp_threshold(pitch)
        if roll is not None:
            self.roll_threshold = _clamp_threshold(roll)
        # The old command was decided against the old thresholds.
        self._reset_command()

    def _thresholds(self):
        return {
            "yaw": self.yaw_threshold,
            "pitch": self.pitch_threshold,
            "roll": self.roll_threshold,
        }

    def status(self):
        pose = None
        if self.pose is not None:
            pose = dict(zip(("yaw", "pitch", "roll"), (round(a, 1) for a in self.pose)))
        return {
            "pose": pose,
            "thresholds": self._thresholds(),
            "recentred": self.recentred,
        }

    def apply_settings(self, data):
        """
        POST /settings body: {"thresholds": {"yaw": 18, "pitch": 12, "roll": 15}}
        (degrees, any subset; 0 disables an axis), and/or {"resetCalibration": true}.
        """
        thresholds = data.get("thresholds")
        if thresholds is not None:
            self.set_thresholds(
                thresholds.get("yaw"), thresholds.get("pitch"), thresholds.get("roll")
            )
        if data.get("resetCalibration"):
            self.reset_calibration()
        return {"thresholds": self._thresholds(), "recentred": self.recentred}

    def _reset_command(self):
        self._candidate = "none"
        self._candidate_count = 0
        self.direction = "none"

    # -- per-frame processing ---------------------------------------------

    def detect(self, frame):
        """
        Find the user's face. Returns a Face, or None.

        The largest face wins: the user is the one sitting at the camera.
        """
        faces = self._detector.detect(frame)
        if not faces:
            return None
        face = max(faces, key=lambda f: f.box[2] * f.box[3])
        if face.box[2] < frame.shape[1] * MIN_FACE_FRACTION:
            return None
        return face

    def process(self, frame):
        """
        Process one BGR frame and update state. Returns the annotated frame.

        Separated from the capture loop so tests can drive it with synthetic
        frames and no camera.
        """
        frame = self._prepare(frame)

        face = self.detect(frame)
        now = time.monotonic()

        if face is None:
            self.detected = False
            self.face_box = None
            self.landmarks = None
            # A dropped frame mid-turn should not stop the chair.
            if now - self._last_seen > LOST_FACE_GRACE_SECONDS:
                self._raw_pose = None
                self.pose = None
                self.strength = (0.0, 0.0)
                self._reset_command()
            return self._annotate(frame)

        pose = pose_from_matrix(face.matrix)
        self.detected = True
        self._last_seen = now
        self.face_box, self.landmarks = face.box, face.points

        if self._raw_pose is None:
            self._raw_pose = list(pose)
        else:
            for i in range(3):
                self._raw_pose[i] += SMOOTHING * (pose[i] - self._raw_pose[i])

        self.pose = tuple(a - o for a, o in zip(self._raw_pose, self.offset))
        yaw, pitch, roll = self.pose
        self.strength = gesture_ratios(
            yaw, pitch, roll,
            self.yaw_threshold, self.pitch_threshold, self.roll_threshold,
        )
        observed = classify(*self.strength, current=self.direction)

        if observed == self._candidate:
            self._candidate_count += 1
        else:
            self._candidate = observed
            self._candidate_count = 1

        if self._candidate_count >= STABLE_FRAMES:
            self.direction = self._candidate

        return self._annotate(frame)

    # -- overlay -----------------------------------------------------------

    def _annotate(self, frame):
        height, width = frame.shape[:2]

        if self.face_box is not None:
            x, y, w, h = (int(v) for v in self.face_box)
            cv2.rectangle(frame, (x, y), (x + w, y + h), (255, 200, 0), 2)
            for px, py in self.landmarks:
                cv2.circle(frame, (int(px), int(py)), 3, (0, 0, 255), -1)

            # Which way the command is pushing, so the user can see what is measured.
            nose = self.landmarks[2]
            h_ratio, v_ratio = self.strength
            tip = (int(nose[0] + h_ratio * w * 0.35), int(nose[1] - v_ratio * w * 0.35))
            cv2.arrowedLine(frame, (int(nose[0]), int(nose[1])), tip, (255, 128, 0), 2)

        if not self.detected:
            banner, colour = "No face detected", (0, 0, 255)
        else:
            banner, colour = f"Direction: {self.direction}", (0, 255, 0)
        cv2.putText(frame, banner, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, colour, 2)

        if self.pose is not None:
            yaw, pitch, roll = self.pose
            cv2.putText(
                frame, f"turn {yaw:+.0f}  nod {pitch:+.0f}  tilt {roll:+.0f} deg",
                (10, 54), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (230, 230, 230), 1,
            )

        self._draw_gauge(frame, width, height)
        return frame

    def _draw_gauge(self, frame, width, height):
        """
        A joystick-style inset: the dot is the current command strength and the
        yellow square is the threshold — the equivalent of marker mode's dead
        zone box, but in angle space so it does not move around the frame.
        """
        size = min(width, height) // 4
        x0, y0 = width - size - 8, height - size - 8
        cx, cy = x0 + size // 2, y0 + size // 2
        half = size // 2
        # Full scale is 2x threshold, so the threshold sits halfway out.
        zone = half // 2

        cv2.rectangle(frame, (x0, y0), (x0 + size, y0 + size), (40, 40, 40), -1)
        cv2.rectangle(frame, (cx - zone, cy - zone), (cx + zone, cy + zone), (0, 255, 255), 1)
        cv2.drawMarker(frame, (cx, cy), (0, 255, 255), cv2.MARKER_CROSS, 8, 1)

        for label, point in (
            ("L", (x0 + 4, cy + 4)), ("R", (x0 + size - 12, cy + 4)),
            ("U", (cx - 4, y0 + 12)), ("D", (cx - 4, y0 + size - 4)),
        ):
            active = self.direction[:1].upper() == label
            cv2.putText(
                frame, label, point, cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                (0, 255, 0) if active else (140, 140, 140), 1,
            )

        if self.detected:
            h_ratio, v_ratio = self.strength
            dot = (
                int(cx + max(-2.0, min(2.0, h_ratio)) * zone),
                int(cy - max(-2.0, min(2.0, v_ratio)) * zone),
            )
            cv2.circle(frame, dot, 5, (0, 0, 255), -1)
