#!/usr/bin/env bash
# Install step for the STAMP harness (submission.yaml `install`).
# Runs once in debian:bookworm with network; only /opt/harness survives.
# Idempotent: re-running reuses the venv and refreshes packages.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="${STAMP_VENV:-/opt/harness/venv}"

if [ ! -x "$VENV/bin/python" ]; then
  uv venv --seed --python 3.12 "$VENV"
fi
if ! "$VENV/bin/python" -m pip --version >/dev/null 2>&1; then
  uv pip install --python "$VENV/bin/python" pip
fi
uv pip install --python "$VENV/bin/python" -r "$SRC/requirements.txt"

# Compiled wheels for the task-container toolkit (spec 3.3.1): one dir per
# CPython tag, unzipped into /tmp/stamp/site by stamp/inject.py when the task
# interpreter matches. Best effort: a failed download never fails the install.
# scipy/ifcopenshell stay harness-side only (too large per tag).
WHEELS="$SRC/toolkit/wheels"
WHEEL_PKGS="numpy openpyxl ezdxf pypdf pdfplumber python-docx lxml pillow shapely"
mkdir -p "$WHEELS"
for v in 3.10 3.11 3.12 3.13; do
  tag="cp${v/./}"
  "$VENV/bin/python" -m pip --disable-pip-version-check download --python-version "$v" --platform manylinux2014_x86_64 \
    --only-binary=:all: --no-deps -d "$WHEELS/$tag" $WHEEL_PKGS \
    || echo "install.sh: wheel download for $tag incomplete (continuing)"
  # dependencies of the above that are compiled or pure, kept small
  "$VENV/bin/python" -m pip --disable-pip-version-check download --python-version "$v" --platform manylinux2014_x86_64 \
    --only-binary=:all: --no-deps -d "$WHEELS/$tag" \
    et-xmlfile pdfminer.six pypdfium2 charset-normalizer cryptography cffi pycparser typing-extensions \
    || true
done
du -sh "$WHEELS" 2>/dev/null || true

# Byte-compile so the read-only runtime root never needs to write .pyc files.
"$VENV/bin/python" -m compileall -q -j 0 "$SRC/stamp" "$SRC/serve.py" "$SRC/harness.py"
"$VENV/bin/python" -m compileall -q -j 0 "$VENV/lib" >/dev/null || true
echo "install.sh: done ($VENV)"
