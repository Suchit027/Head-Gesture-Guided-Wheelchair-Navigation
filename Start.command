#!/bin/bash
# Double-click to start the simulator (macOS). Terminal opens and shows what is
# happening; close that window to stop.
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is not installed. Get it from https://www.python.org/downloads/"
  echo "then double-click Start again."
  read -r -p "Press Enter to close." _
  exit 1
fi

python3 start.py "$@"
status=$?
# Keep the window open on failure so the message can be read.
if [ $status -ne 0 ]; then
  read -r -p "Press Enter to close." _
fi
exit $status
