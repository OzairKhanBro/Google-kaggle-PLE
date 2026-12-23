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
SCULTA_VERSION="v0.4.7"
SCULTA_URL="https://github.com/wrong-nebula/sculta/releases/download/$SCULTA_VERSION"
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
  if download "$SCULTA_URL/sculta-linux-$arch-musl.tar.gz" "$tmp/sculta.tgz" \
    && echo "$sha  $tmp/sculta.tgz" | sha256sum -c --status - \
    && tar xzf "$tmp/sculta.tgz" -C "$tmp" sculta; then
    mkdir -p "$dest" && install -m 0755 "$tmp/sculta" "$dest/sculta"
    echo "install.sh: sculta $SCULTA_VERSION ($arch) -> $dest/sculta"
  else
    echo "install.sh: WARNING sculta $SCULTA_VERSION ($arch) download or sha256 check failed (continuing without it)"
  fi
  rm -rf "$tmp"
}
fetch_sculta x86_64 6372c368ff2fd2c5525d400ef1746ea8765617c0c0f701809933027d6d107f29 || true
fetch_sculta aarch64 214a9b47ebfdcca1d7e2f16b012c8f73300663c81f85b783384d12f1ae4e532d || true

# Bob renderer (playbook 3d-rendering-bob): static MIT binary for photoreal renders
# and animation; Sculta stays the geometry kernel. Pinned to a tag and sha256, not
# the upstream `curl | sh` installer, which follows latest. x86_64 Linux only.
BOB_VERSION="v1.2.1"
BOB_SHA256="514a1551e8c2d6227d5ac0cdfaa4846bd4540b250cae3ec624b8a8ff58308059"
fetch_bob() {
  local dest="$SRC/toolkit/bin/x86_64" tmp
  tmp="$(mktemp -d)"
  if download "https://github.com/bndrwe/bob/releases/download/$BOB_VERSION/bob-linux-x86_64" "$tmp/bob" \
    && echo "$BOB_SHA256  $tmp/bob" | sha256sum -c --status -; then
    mkdir -p "$dest" && install -m 0755 "$tmp/bob" "$dest/bob"
    echo "install.sh: bob $BOB_VERSION (x86_64) -> $dest/bob"
  else
    echo "install.sh: WARNING bob $BOB_VERSION download or sha256 check failed (continuing without it)"
  fi
  rm -rf "$tmp"
}
fetch_bob || true

# Byte-compile so the read-only runtime root never needs to write .pyc files.
"$VENV/bin/python" -m compileall -q -j 0 "$SRC/stamp" "$SRC/serve.py" "$SRC/harness.py"
"$VENV/bin/python" -m compileall -q -j 0 "$VENV/lib" >/dev/null || true
echo "install.sh: done ($VENV)"
