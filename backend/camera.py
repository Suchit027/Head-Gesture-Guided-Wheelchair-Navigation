"""
Camera ownership shared by every gesture tracker.

Opening the device, running the capture loop on a background thread, and
releasing the device on shutdown are the same whatever is being tracked, and
they are the part that took real debugging to get right (see DEVELOPER.md,
"Camera lifecycle"). Each tracker subclasses CameraTracker and supplies only
process(), which turns one BGR frame into a direction and an annotated frame.

No Flask dependency, so trackers stay testable headlessly.
"""

import sys
import threading
import time
import traceback

import cv2
import numpy as np

DIRECTIONS = ("left", "right", "up", "down", "none")


def _capture_backends():
    """
    Capture backends to try, best first, for the current platform.

    CAP_ANY is always last so that an unusual setup still gets OpenCV's own
    default rather than no attempt at all.
    """
    if sys.platform == "win32":
        # DirectShow first: MSMF is OpenCV's default on Windows but often takes
        # several seconds to open a built-in webcam, or fails on it entirely.
        return [
            ("DirectShow", cv2.CAP_DSHOW),
            ("Media Foundation", cv2.CAP_MSMF),
            ("default", cv2.CAP_ANY),
        ]
    if sys.platform == "darwin":
        return [("AVFoundation", cv2.CAP_AVFOUNDATION), ("default", cv2.CAP_ANY)]
    return [("V4L2", cv2.CAP_V4L2), ("default", cv2.CAP_ANY)]


def _camera_error_message():
    """Platform-specific guidance for a camera that will not open."""
    if sys.platform == "win32":
        return (
            "Could not open the camera. Check Settings > Privacy & security > "
            "Camera, allow desktop apps to access it, and close any other app "
            "using the webcam (Teams, Zoom, the Camera app)."
        )
    if sys.platform == "darwin":
        return (
            "Could not open the camera. On macOS, grant camera access to your "
            "terminal in System Settings > Privacy & Security > Camera."
        )
    return (
        "Could not open the camera. Check that /dev/video0 exists and that your "
        "user is in the 'video' group."
    )


class CameraTracker:
    """
    Owns the camera and derives a gesture command from each frame.

    A single instance runs on a background thread so that the camera is opened
    exactly once. An earlier implementation opened a capture inside the
    video-stream request handler, so a second viewer — or a page refresh —
    fought the first for the device, and no direction was produced at all when
    nobody was watching the stream.

    Subclasses implement process(), and override calibrate(), status() and
    apply_settings() as their method requires.
    """

    #: Short identifier reported to the frontend as `method`.
    method = "base"
    #: What the startup log says is being tracked.
    describes = "head gestures"

    def __init__(self, camera_index=0, mirror=True):
        self.camera_index = camera_index
        # Mirroring makes the preview behave like a mirror, so moving your head
        # to your right moves it right on screen. Without it left and right are
        # inverted, which for a training tool is worse than useless.
        self.mirror = mirror

        self.direction = "none"
        self.detected = False
        self.calibrated = False
        self.frame_size = (0, 0)  # (width, height)
        self.camera_ok = False
        self.error = None

        self._jpeg = None
        self._capture = None
        # An Event rather than a bool so that stop() called before the capture
        # thread is first scheduled still stops it: a bool set to True at the
        # top of run() would clobber the stop and loop forever.
        self._stop_event = threading.Event()
        self._thread = None
        self._release_lock = threading.Lock()

    # -- per-method hooks --------------------------------------------------

    def process(self, frame):
        """Process one BGR frame, update state, return the annotated frame."""
        raise NotImplementedError

    def calibrate(self):
        """Adopt the current pose as neutral. Returns True on success."""
        return False

    def status(self):
        """Method-specific fields merged into GET /status."""
        return {}

    def apply_settings(self, data):
        """
        Apply a POST /settings body. Returns the current settings.

        Raises ValueError/TypeError/AttributeError for a malformed body.
        """
        return {}

    def _prepare(self, frame):
        """Mirror (or copy) the frame and record its size."""
        if self.mirror:
            frame = cv2.flip(frame, 1)
        else:
            # flip() already returns a new array; without it the annotations
            # would be drawn into the caller's frame. The capture loop never
            # reuses a frame so this only shows up in tests, which is precisely
            # the case these modules are meant to support.
            frame = frame.copy()
        height, width = frame.shape[:2]
        self.frame_size = (width, height)
        return frame

    # -- capture loop ------------------------------------------------------

    def open_camera(self):
        """
        Open the capture device. Returns True on success.

        This must be called from the *main* thread on macOS. AVFoundation
        raises its permission prompt on the main run loop, and OpenCV refuses
        to request authorization from a worker thread ("can not spin main run
        loop from other thread"), so opening the camera inside the capture
        thread makes the first run fail even when the user would have granted
        access.

        Backends are tried in platform-appropriate order because OpenCV's
        default choice is not reliable everywhere — most notably on Windows,
        where MSMF is the default but frequently stalls for several seconds or
        fails outright on built-in webcams.
        """
        for name, backend in _capture_backends():
            capture = cv2.VideoCapture(self.camera_index, backend)

            # isOpened() alone is not enough: some backends report success and
            # then fail on the first read.
            if capture.isOpened():
                ok, _ = capture.read()
                if ok:
                    self._capture = capture
                    self.camera_ok = True
                    self.error = None
                    print(f"Camera opened via {name}. Tracking {self.describes}.")
                    return True
            capture.release()

        self.camera_ok = False
        self.error = _camera_error_message()
        if self.camera_index != 0:
            # A wrong camera number looks exactly like a permissions problem.
            self.error = (
                f"Camera {self.camera_index} not found or not available — check "
                f"the camera number (0 is the built-in camera). " + self.error
            )
        print(f"Error: {self.error}")
        self._jpeg = self._placeholder_jpeg("No camera available")
        self._capture = None
        return False

    def start(self):
        """
        Run the capture loop on a background thread. Returns True if it started.

        The camera must already be open — see open_camera() for why that has to
        happen on the main thread. The thread is a daemon so that a hard exit
        can never hang on it, but stop() joins it explicitly, because on the
        ordinary shutdown path we want the device released deliberately rather
        than left for the kernel to reclaim.
        """
        if self._capture is None or self._thread is not None:
            return False

        self._thread = threading.Thread(
            target=self.run, daemon=True, name=f"{self.method}-capture"
        )
        self._thread.start()
        return True

    def run(self):
        """Capture loop. Safe to run on a background thread once the camera is open."""
        if self._capture is None:
            return

        try:
            while not self._stop_event.is_set():
                ok, frame = self._capture.read()
                if not ok:
                    time.sleep(0.05)
                    continue

                # One bad frame must not kill this thread. If it did, the last
                # command would stay frozen in self.direction — a held "up"
                # would keep accelerating the chair with nothing watching.
                try:
                    annotated = self.process(frame)
                except Exception as exc:  # noqa: BLE001 - any failure, same response
                    self._on_frame_error(exc)
                    continue
                self._frame_errors = 0

                ok, buffer = cv2.imencode(".jpg", annotated)
                if ok:
                    self._jpeg = buffer.tobytes()
        finally:
            self._release()

    def _on_frame_error(self, exc):
        """Drop to a safe state after a frame fails, and say so without
        flooding the log if it keeps failing."""
        self.direction = "none"
        self.detected = False
        self._frame_errors = getattr(self, "_frame_errors", 0) + 1
        if self._frame_errors == 1:
            traceback.print_exc()
        elif self._frame_errors % 300 == 0:
            print(f"Still failing to process frames ({self._frame_errors} in a row): {exc}")
        # Back off so a persistent failure does not spin a core.
        time.sleep(0.05)

    def stop(self, timeout=2.0):
        """
        Stop tracking and release the camera.

        Idempotent, and safe to call from a signal handler or a watchdog
        thread — which is the point: this is what turns the camera light off
        when the process is told to go away.

        The capture thread is joined first so the device is released by the
        thread that owns it. If it is still inside a blocking read() when the
        timeout expires, the release is deliberately *not* forced: tearing a
        capture down underneath an in-flight read crashes the AVFoundation and
        MSMF backends, and process exit closes the handle anyway.
        """
        self._stop_event.set()

        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
            if thread.is_alive():
                return False

        self._thread = None
        self._release()
        return True

    def _release(self):
        """Release the capture device. Safe from any thread, any number of times."""
        with self._release_lock:
            capture = self._capture
            self._capture = None

        if capture is not None:
            capture.release()
            self.camera_ok = False

    def latest_jpeg(self):
        return self._jpeg

    @staticmethod
    def _placeholder_jpeg(message):
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        cv2.putText(
            frame, message, (60, 240), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2
        )
        ok, buffer = cv2.imencode(".jpg", frame)
        return buffer.tobytes() if ok else b""
