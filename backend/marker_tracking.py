"""
Green-marker head gesture tracking.

A small green ball is mounted on the user's head with an elastic band. Its
position is tracked in HSV space and the *displacement from a calibrated rest
position* is interpreted as a command — left, right, up, down, or none.

Displacement from rest is used rather than absolute screen zones because the
camera is never in the same place twice, and a user's neutral head position
differs from session to session. Calibrating once at the start makes the
gesture thresholds mean the same thing for everyone.

This module has no Flask dependency so the detection logic can be tested
headlessly against synthetic frames.
"""

import time

import cv2
import numpy as np

from camera import CameraTracker

# Default HSV window for "green". Hue 40-90 covers yellow-green through cyan-
# green; the saturation and value floors reject grey and near-black pixels that
# would otherwise register as very dark green under poor lighting.
DEFAULT_LOWER_GREEN = (40, 80, 60)
DEFAULT_UPPER_GREEN = (90, 255, 255)

# Smallest blob accepted, as a fraction of frame area. Filters out speckle
# without rejecting a ball seen from across a room.
MIN_AREA_FRACTION = 0.0004

# How round a contour must be to count as the ball. A perfect circle scores
# 1.0; the upper bound allows for discretisation noise on small blobs.
MIN_CIRCULARITY = 0.6
MAX_CIRCULARITY = 1.3

# Dead zone around the rest position, as a *half*-extent fraction of frame
# width/height — the drawn box is twice these across. Below this the user is
# considered to be holding still.
#
# Bigger means a more deliberate head movement is needed to issue a command,
# which is calmer to drive but harder for someone with limited neck movement;
# smaller is twitchier and will pick up ordinary postural sway. There is no
# single right answer — it depends on the user's range of movement and how far
# they sit from the camera — so both are tunable at runtime via POST /settings.
DEAD_ZONE_X = 0.09
DEAD_ZONE_Y = 0.075

# Guard rails for runtime tuning. Below the floor the tracker would react to
# smoothing noise; above the ceiling opposite edges of the box approach the
# frame edge and some directions become unreachable.
MIN_DEAD_ZONE = 0.01
MAX_DEAD_ZONE = 0.35

# Consecutive agreeing frames before a new direction is committed. Prevents a
# single noisy frame from jerking the chair.
STABLE_FRAMES = 3

# Weight of each new observation in the position smoother. Lower is smoother
# but adds lag; this is a compromise that removes jitter without a perceptible
# delay at 30 fps.
SMOOTHING = 0.5

# Frames of stable detection required before auto-calibrating at startup.
AUTO_CALIBRATE_FRAMES = 15

# Marker must be missing this long before the direction falls back to "none".
LOST_MARKER_GRACE_SECONDS = 0.3


def detect_marker(frame_hsv, lower_green, upper_green, frame_area):
    """
    Locate the green ball in an HSV frame.

    Returns ((x, y), radius, mask) or (None, None, mask) if no acceptable blob
    is present. The largest qualifying contour wins — the original script
    dispatched a command for *every* qualifying contour, so with two green
    objects in shot the last one iterated silently decided the command.
    """
    mask = cv2.inRange(frame_hsv, np.array(lower_green), np.array(upper_green))

    # Opening removes speckle; closing fills the highlight that a glossy ball
    # shows under a bright lamp, which would otherwise split it into two blobs.
    kernel = np.ones((5, 5), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    min_area = frame_area * MIN_AREA_FRACTION
    best = None
    best_area = 0.0

    for contour in contours:
        area = cv2.contourArea(contour)
        if area < min_area or area <= best_area:
            continue

        perimeter = cv2.arcLength(contour, True)
        if perimeter <= 0:
            continue

        circularity = 4 * np.pi * area / (perimeter ** 2)
        if not (MIN_CIRCULARITY < circularity < MAX_CIRCULARITY):
            continue

        (x, y), radius = cv2.minEnclosingCircle(contour)
        best = ((float(x), float(y)), float(radius))
        best_area = area

    if best is None:
        return None, None, mask
    return best[0], best[1], mask


def classify(dx, dy, width, height, dead_zone_x=DEAD_ZONE_X, dead_zone_y=DEAD_ZONE_Y):
    """
    Turn a displacement from rest into a command.

    Only one direction is ever returned. The wheelchair model treats speed as
    persistent — up/down change it, left/right steer without altering it — so a
    single command per frame is sufficient and matches how the frontend and the
    original detector both behave.

    The dominant axis wins, measured relative to each axis's own dead zone, so
    a mostly-sideways tilt does not register as "up" just because the vertical
    threshold happens to be smaller.

    The dead zones default to the module constants so existing callers and
    tests keep working, but the tracker passes its own tunable values.
    """
    zone_x = width * dead_zone_x
    zone_y = height * dead_zone_y

    over_x = abs(dx) / zone_x if zone_x > 0 else 0.0
    over_y = abs(dy) / zone_y if zone_y > 0 else 0.0

    if over_x < 1.0 and over_y < 1.0:
        return "none"

    if over_x >= over_y:
        return "right" if dx > 0 else "left"
    return "down" if dy > 0 else "up"


class MarkerTracker(CameraTracker):
    """
    Tracks a green ball on the user's head. Camera ownership and the capture
    loop live in CameraTracker; this class only interprets frames.
    """

    method = "marker"
    describes = "green marker"

    def __init__(self, camera_index=0, mirror=True):
        super().__init__(camera_index=camera_index, mirror=mirror)

        self.lower_green = list(DEFAULT_LOWER_GREEN)
        self.upper_green = list(DEFAULT_UPPER_GREEN)

        self.dead_zone_x = DEAD_ZONE_X
        self.dead_zone_y = DEAD_ZONE_Y

        self.rest = None          # (x, y) rest position of the marker
        self.position = None      # smoothed current position
        self.radius = 0.0

        self._candidate = "none"
        self._candidate_count = 0
        self._stable_detections = 0
        self._last_seen = 0.0

    # -- calibration -------------------------------------------------------

    def calibrate(self):
        """Adopt the current marker position as the neutral rest position."""
        # Snapshot: this runs on a request thread, beside the capture thread.
        position = self.position
        if position is None:
            return False
        self.rest = tuple(position)
        self.calibrated = True
        self._candidate = "none"
        self._candidate_count = 0
        self.direction = "none"
        return True

    def set_hsv_range(self, lower, upper):
        self.lower_green = [int(v) for v in lower]
        self.upper_green = [int(v) for v in upper]

    def set_dead_zone(self, dead_zone_x, dead_zone_y):
        """
        Resize the neutral zone, as half-extent fractions of the frame.

        Clamped rather than rejected: this is a live tuning knob turned while
        someone is sitting in front of the camera, and silently holding the
        nearest usable value beats dropping them into a state where no gesture
        registers at all.
        """
        self.dead_zone_x = min(MAX_DEAD_ZONE, max(MIN_DEAD_ZONE, float(dead_zone_x)))
        self.dead_zone_y = min(MAX_DEAD_ZONE, max(MIN_DEAD_ZONE, float(dead_zone_y)))

        # The old command was derived against the previous zone, so drop it and
        # re-derive rather than leaving the chair driving on a stale decision.
        self._candidate = "none"
        self._candidate_count = 0
        self.direction = "none"

    def status(self):
        return {
            "rest": self.rest,
            "position": self.position,
            "hsv": {"lower": self.lower_green, "upper": self.upper_green},
            "deadZone": {"x": self.dead_zone_x, "y": self.dead_zone_y},
        }

    def apply_settings(self, data):
        """
        Retune the colour window and the neutral zone. Each field is optional,
        so either can be adjusted without disturbing the other.
        """
        lower = data.get("lower", self.lower_green)
        upper = data.get("upper", self.upper_green)
        if len(lower) != 3 or len(upper) != 3:
            raise ValueError("lower and upper must each have 3 values")
        self.set_hsv_range(lower, upper)

        dead_zone = data.get("deadZone")
        if dead_zone is not None:
            self.set_dead_zone(
                dead_zone.get("x", self.dead_zone_x),
                dead_zone.get("y", self.dead_zone_y),
            )

        return {
            "hsv": {"lower": self.lower_green, "upper": self.upper_green},
            "deadZone": {"x": self.dead_zone_x, "y": self.dead_zone_y},
        }

    # -- per-frame processing ---------------------------------------------

    def process(self, frame):
        """
        Process one BGR frame and update state. Returns the annotated frame.

        Separated from the capture loop so tests can drive it with synthetic
        frames and no camera.
        """
        frame = self._prepare(frame)
        height, width = frame.shape[:2]

        frame_hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        position, radius, mask = detect_marker(
            frame_hsv, self.lower_green, self.upper_green, width * height
        )

        now = time.monotonic()

        if position is None:
            self.detected = False
            self._stable_detections = 0
            # Only give up on the marker after a short grace period: a single
            # dropped frame while the user turns should not stop the chair.
            if now - self._last_seen > LOST_MARKER_GRACE_SECONDS:
                self.direction = "none"
                self._candidate = "none"
                self._candidate_count = 0
        else:
            self.detected = True
            self._last_seen = now
            self.radius = radius

            if self.position is None:
                self.position = list(position)
            else:
                # Exponential smoothing on the marker centre.
                self.position[0] += SMOOTHING * (position[0] - self.position[0])
                self.position[1] += SMOOTHING * (position[1] - self.position[1])

            self._stable_detections += 1
            if not self.calibrated and self._stable_detections >= AUTO_CALIBRATE_FRAMES:
                self.calibrate()

            if self.calibrated:
                dx = self.position[0] - self.rest[0]
                dy = self.position[1] - self.rest[1]
                observed = classify(
                    dx, dy, width, height, self.dead_zone_x, self.dead_zone_y
                )

                # Require several agreeing frames before committing, so noise
                # around a threshold cannot oscillate the command.
                if observed == self._candidate:
                    self._candidate_count += 1
                else:
                    self._candidate = observed
                    self._candidate_count = 1

                if self._candidate_count >= STABLE_FRAMES:
                    self.direction = self._candidate

        return self._annotate(frame, mask)

    # -- overlay -----------------------------------------------------------

    def _annotate(self, frame, mask):
        height, width = frame.shape[:2]

        if self.calibrated and self.rest is not None:
            rest = (int(self.rest[0]), int(self.rest[1]))
            zone_x = int(width * self.dead_zone_x)
            zone_y = int(height * self.dead_zone_y)

            # Dead zone: inside this rectangle the user is holding still.
            cv2.rectangle(
                frame,
                (rest[0] - zone_x, rest[1] - zone_y),
                (rest[0] + zone_x, rest[1] + zone_y),
                (0, 255, 255),
                2,
            )
            cv2.drawMarker(frame, rest, (0, 255, 255), cv2.MARKER_CROSS, 14, 2)

            # Direction labels around the dead zone.
            for label, point in (
                ("LEFT", (rest[0] - zone_x - 60, rest[1] + 5)),
                ("RIGHT", (rest[0] + zone_x + 10, rest[1] + 5)),
                ("UP", (rest[0] - 12, rest[1] - zone_y - 12)),
                ("DOWN", (rest[0] - 20, rest[1] + zone_y + 26)),
            ):
                active = self.direction == label.lower()
                cv2.putText(
                    frame, label, point, cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    (0, 255, 0) if active else (140, 140, 140), 2,
                )

            if self.position is not None:
                cv2.line(
                    frame, rest,
                    (int(self.position[0]), int(self.position[1])),
                    (255, 128, 0), 2,
                )

        if self.detected and self.position is not None:
            centre = (int(self.position[0]), int(self.position[1]))
            cv2.circle(frame, centre, max(4, int(self.radius)), (0, 0, 255), 2)
            cv2.circle(frame, centre, 3, (0, 0, 255), -1)

        # Status banner.
        if not self.detected:
            banner, colour = "No green marker detected", (0, 0, 255)
        elif not self.calibrated:
            banner, colour = "Hold still - calibrating...", (0, 200, 255)
        else:
            banner, colour = f"Direction: {self.direction}", (0, 255, 0)

        cv2.putText(frame, banner, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, colour, 2)

        # A small mask inset makes bad lighting or a wrong HSV range obvious at
        # a glance, which is the usual reason green tracking fails.
        inset_w, inset_h = width // 5, height // 5
        inset = cv2.resize(mask, (inset_w, inset_h))
        frame[height - inset_h:, width - inset_w:] = cv2.cvtColor(inset, cv2.COLOR_GRAY2BGR)
        cv2.rectangle(
            frame, (width - inset_w, height - inset_h), (width - 1, height - 1),
            (200, 200, 200), 1,
        )

        return frame
