#!/bin/bash

# Copyright (C) 2025 Jamie Kuppens
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

# Wrapper script to run download-yt-subtitles.py with automatic restarts
# to work around YT-DLP memory leak

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_SCRIPT="$SCRIPT_DIR/download-yt-subtitles.py"

echo "Starting subtitle processing with automatic restarts..."
echo "Script will restart every 100 videos to avoid memory leaks."
echo

run_count=0

while true; do
    run_count=$((run_count + 1))
    echo "=== Run #$run_count started at $(date) ==="

    # Run the Python script and capture exit code
    set +e
    python3 "$PYTHON_SCRIPT"
    exit_code=$?
    set -e

    echo "=== Run #$run_count finished with exit code $exit_code at $(date) ==="
    echo

    # If exit code is 5, restart the process
    if [ $exit_code -eq 5 ]; then
        echo "Exit code 5 detected - restarting to clear memory..."
        echo
        continue
    fi

    # Any other exit code means we should stop
    echo "Exit code $exit_code detected - stopping wrapper."
    exit $exit_code
done
