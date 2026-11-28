#!/usr/bin/env python3
"""
Start the wheelchair training simulator with one command.

    python3 start.py                 # face tracking, no ball (default)
    python3 start.py --method marker # green-ball tracking

Or double-click Start.command (macOS) / Start.bat (Windows).

What it does, skipping any step that is already done:

1. Creates a Python environment in .venv and installs the backend's packages.
2. Builds the simulator into out/ — only if it is missing or its sources have
   changed, and only this step needs Node.js. A copy of the project that
   already contains out/ runs without Node at all.
3. Starts the tracking backend, which also serves the simulator, waits for it
   to come up, and opens it in the browser.

Close the window (or press Ctrl-C) to stop; the camera is released either way.

Standard library only: this has to run on a bare Python before anything else
is installed.
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
VENV = os.path.join(ROOT, ".venv")
REQUIREMENTS = os.path.join(ROOT, "backend", "requirements.txt")
BACKEND = os.path.join(ROOT, "backend", "head_movement_detection.py")
OUT = os.path.join(ROOT, "out")
NODE_MODULES = os.path.join(ROOT, "node_modules")
PACKAGE_LOCK = os.path.join(ROOT, "package-lock.json")

# Everything the static build is made from. A change to any of these after the
# last build triggers a rebuild.
FRONTEND_SOURCES = [
    "app", "components", "lib", "styles", "public",
    "package.json", "package-lock.json", "next.config.mjs", "tsconfig.json",
    "tailwind.config.ts", "postcss.config.mjs", "components.json",
]

MIN_PYTHON = (3, 9)
DEFAULT_PORT = 5001

# The first face-mode run downloads a 3.7 MB model before the server is up.
STARTUP_TIMEOUT_SECONDS = 180


def say(message):
    print(f"[start] {message}", flush=True)


def fail(message):
    print(f"\n[start] Could not start: {message}\n", file=sys.stderr, flush=True)
    sys.exit(1)


def sha256_of(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def read_stamp(path):
    try:
        with open(path) as handle:
            return handle.read().strip()
    except OSError:
        return None


def write_stamp(path, value):
    with open(path, "w") as handle:
        handle.write(value)


def run(command, what, **kwargs):
    """Run a setup step, streaming its output; stop with a clear message on failure."""
    try:
        result = subprocess.run(command, cwd=ROOT, **kwargs)
    except OSError as exc:
        fail(f"{what} failed to run: {exc}")
    if result.returncode != 0:
        fail(f"{what} failed (exit code {result.returncode}). The output above says why.")


# -- backend environment ------------------------------------------------------

def venv_python():
    if sys.platform == "win32":
        return os.path.join(VENV, "Scripts", "python.exe")
    return os.path.join(VENV, "bin", "python")


def ensure_backend():
    python = venv_python()
    if not os.path.isfile(python):
        say("Creating the Python environment in .venv ...")
        run([sys.executable, "-m", "venv", VENV], "Creating the Python environment")

    stamp = os.path.join(VENV, ".requirements.sha256")
    wanted = sha256_of(REQUIREMENTS)
    if read_stamp(stamp) == wanted:
        return python

    say("Installing backend packages (the first time takes a few minutes) ...")
    pip = [python, "-m", "pip", "install", "--disable-pip-version-check"]
    # opencv-python and opencv-contrib-python install the same cv2 module over
    # each other; an environment from before face mode may hold the former.
    # This environment is ours, so fix that rather than just warning about it.
    probe = subprocess.run(
        [python, "-c", "import importlib.metadata as m; m.version('opencv-python')"],
        capture_output=True,
    )
    if probe.returncode == 0:
        say("Replacing opencv-python with opencv-contrib-python ...")
        run([python, "-m", "pip", "uninstall", "-y", "opencv-python",
             "opencv-contrib-python"], "Removing the conflicting OpenCV package")
    run(pip + ["-r", REQUIREMENTS], "Installing backend packages")
    write_stamp(stamp, wanted)
    return python


# -- frontend build -----------------------------------------------------------

def newest_mtime(path):
    if os.path.isfile(path):
        return os.path.getmtime(path)
    newest = 0.0
    for directory, _dirs, files in os.walk(path):
        for name in files:
            newest = max(newest, os.path.getmtime(os.path.join(directory, name)))
    return newest


def frontend_is_stale():
    index = os.path.join(OUT, "index.html")
    if not os.path.isfile(index):
        return True
    built = os.path.getmtime(index)
    sources = (os.path.join(ROOT, s) for s in FRONTEND_SOURCES)
    return any(newest_mtime(s) > built for s in sources if os.path.exists(s))


def ensure_frontend(force=False):
    has_build = os.path.isfile(os.path.join(OUT, "index.html"))
    if not force and not frontend_is_stale():
        return

    npm = shutil.which("npm")
    if npm is None:
        if has_build and not force:
            say("The simulator's sources changed but Node.js is not installed; "
                "using the existing build.")
            return
        fail("building the simulator needs Node.js 18 or newer, once. Install it "
             "from https://nodejs.org and run this again — or use a copy of the "
             "project that already contains the 'out' folder.")

    lock_stamp = os.path.join(NODE_MODULES, ".start-lock.sha256")
    lock_hash = sha256_of(PACKAGE_LOCK)
    if read_stamp(lock_stamp) != lock_hash:
        say("Installing the simulator's packages (the first time takes a few minutes) ...")
        # ci, not install: install rewrites package-lock.json.
        run([npm, "ci", "--legacy-peer-deps", "--no-audit", "--no-fund"],
            "Installing the simulator's packages")
        write_stamp(lock_stamp, lock_hash)

    say("Building the simulator ...")
    env = os.environ.copy()
    # Would bake an absolute backend address into the build; the served build
    # must use its own origin.
    env.pop("NEXT_PUBLIC_BACKEND_URL", None)
    run([npm, "run", "build"], "Building the simulator", env=env)


# -- running ------------------------------------------------------------------

def backend_status(port):
    """The running backend's /status, or None if nothing of ours answers."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/status", timeout=1) as response:
            data = json.loads(response.read())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and "method" in data else None


def port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def wait_for_backend(process, port):
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return None
        status = backend_status(port)
        if status is not None:
            return status
        time.sleep(0.5)
    return None


def stop(process):
    """Stop the backend. Ctrl-C reaches it directly too; this covers the rest."""
    if process.poll() is not None:
        return
    try:
        process.wait(timeout=5)  # it may already be shutting down on Ctrl-C
        return
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        pass
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()


def parse_args():
    parser = argparse.ArgumentParser(
        description="Start the wheelchair training simulator: tracking backend "
                    "and simulator together, in one window."
    )
    parser.add_argument("--method", choices=("face", "marker"), default="face",
                        help="face: no ball, no calibration (default). "
                             "marker: green ball on the head.")
    parser.add_argument("--camera", type=int, default=0,
                        help="Camera number: 0 is the built-in camera (default), "
                             "1 is usually a USB webcam.")
    parser.add_argument("--port", type=int,
                        default=int(os.environ.get("PORT", DEFAULT_PORT)),
                        help=f"Port to serve on (default {DEFAULT_PORT}).")
    parser.add_argument("--no-browser", action="store_true",
                        help="Do not open the browser automatically.")
    parser.add_argument("--rebuild", action="store_true",
                        help="Rebuild the simulator even if it looks up to date.")
    parser.add_argument("--setup-only", action="store_true",
                        help="Install and build, then exit without starting.")
    return parser.parse_args()


def main():
    args = parse_args()
    url = f"http://localhost:{args.port}/"

    if sys.version_info < MIN_PYTHON:
        fail(f"Python {'.'.join(map(str, MIN_PYTHON))} or newer is needed; this is "
             f"{platform.python_version()}. Get it from https://www.python.org/downloads/")

    if (args.method == "face" and sys.platform == "darwin"
            and platform.machine() == "x86_64"):
        fail("face tracking needs MediaPipe, which does not support Intel Macs. "
             "Use the green-ball method instead:  python3 start.py --method marker")

    if not args.setup_only:
        running = backend_status(args.port)
        if running is not None:
            say(f"Already running ({running['method']} tracking) — opening {url}")
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        if port_in_use(args.port):
            fail(f"port {args.port} is used by another program. Try: "
                 f"python3 start.py --port {args.port + 1}")

    python = ensure_backend()
    ensure_frontend(force=args.rebuild)

    if args.setup_only:
        say("Setup complete.")
        return 0

    env = os.environ.copy()
    env["PORT"] = str(args.port)
    say(f"Starting {args.method} tracking ...")
    process = subprocess.Popen(
        [python, BACKEND, "--method", args.method, "--camera", str(args.camera)],
        cwd=ROOT, env=env,
    )

    try:
        status = wait_for_backend(process, args.port)
        if status is None:
            stop(process)
            fail("the tracking backend did not start. The messages above say why.")

        print()
        say(f"Simulator running at {url}")
        if not status.get("cameraOk"):
            say("WARNING: no camera. " + (status.get("error") or "")
                + " After fixing it, close this window and start again.")
        say("Close this window, or press Ctrl-C, to stop.")
        print()
        if not args.no_browser:
            webbrowser.open(url)

        return process.wait()
    except KeyboardInterrupt:
        say("Stopping ...")
        stop(process)
        return 0


if __name__ == "__main__":
    sys.exit(main())
