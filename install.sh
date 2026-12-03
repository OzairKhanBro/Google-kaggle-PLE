#!/usr/bin/env bash
# Install step for the STAMP harness (submission.yaml `install`).
# Runs once in debian:bookworm with network; only /opt/harness survives.
# Idempotent: re-running reuses the venv and refreshes packages.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="${STAMP_VENV:-/opt/harness/venv}"

if [ ! -x "$VENV/bin/python" ]; then
  uv venv --python 3.12 "$VENV"
fi
uv pip install --python "$VENV/bin/python" -r "$SRC/requirements.txt"

# Task A6 extends this script with the manylinux wheel download for the
# task-container toolkit (toolkit/wheels/cp3XY).

# Byte-compile so the read-only runtime root never needs to write .pyc files.
"$VENV/bin/python" -m compileall -q -j 0 "$SRC/stamp" "$SRC/serve.py" "$SRC/harness.py"
"$VENV/bin/python" -m compileall -q -j 0 "$VENV/lib" >/dev/null || true
echo "install.sh: done ($VENV)"
