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

# Sculta geometry kernel (plan B3c): static musl CLI, GPL-3.0, called only as a
# separate process. Never committed (toolkit/bin/ is gitignored); downloaded here
# per arch, sha256-pinned, and shipped to the task container as bin/sculta by
# stamp/inject.py. Best effort: a failure warns and the install continues.
# The v0.4.6 release archives still use the pre-rename asset prefix and binary
# name, held only in SCULTA_ASSET; the binary is installed as `sculta`.
SCULTA_VERSION="v0.4.6"
SCULTA_URL="https://github.com/wrong-nebula/sculta/releases/download/$SCULTA_VERSION"
SCULTA_ASSET="forma"  # upstream asset prefix and archive member name (unchanged since the rename)
download() {  # curl when present, else the venv's Python (bookworm base may lack curl)
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --retry 3 -o "$2" "$1"
  else
    "$VENV/bin/python" -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' "$1" "$2"
  fi
}
fetch_sculta() {
  local arch="$1" sha="$2" dest="$SRC/toolkit/bin/$1" tmp
  tmp="$(mktemp -d)"
  if download "$SCULTA_URL/$SCULTA_ASSET-linux-$arch-musl.tar.gz" "$tmp/sculta.tgz" \
    && echo "$sha  $tmp/sculta.tgz" | sha256sum -c --status - \
    && tar xzf "$tmp/sculta.tgz" -C "$tmp" "$SCULTA_ASSET"; then
    mkdir -p "$dest" && install -m 0755 "$tmp/$SCULTA_ASSET" "$dest/sculta"
    echo "install.sh: sculta $SCULTA_VERSION ($arch) -> $dest/sculta"
  else
    echo "install.sh: WARNING sculta $SCULTA_VERSION ($arch) download or sha256 check failed (continuing without it)"
  fi
  rm -rf "$tmp"
}
fetch_sculta x86_64 28716daf052b2cbb61773b75af420fb7f5ccf04e3617fb230baa583d2966fcd4 || true
fetch_sculta aarch64 834b47f404d839d8c5e87c5c0948fba8868d5cf6e2d9c7588976b7ae2a8a8e51 || true

# Byte-compile so the read-only runtime root never needs to write .pyc files.
"$VENV/bin/python" -m compileall -q -j 0 "$SRC/stamp" "$SRC/serve.py" "$SRC/harness.py"
"$VENV/bin/python" -m compileall -q -j 0 "$VENV/lib" >/dev/null || true
echo "install.sh: done ($VENV)"
