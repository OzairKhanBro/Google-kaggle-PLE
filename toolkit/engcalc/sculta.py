"""Sculta geometry kernel wrapper: run Sculta-Pipe scripts, parse the report, read OBJ meshes.

Sculta (``wrong-nebula/sculta``, pinned v0.4.6, GPL-3.0) is a static musl Rust CLI
that evaluates the declarative Sculta-Pipe language into watertight polyhedral
solids. The harness never links or ships its source: ``install.sh`` downloads
the binary into ``toolkit/bin/<arch>/sculta`` (sha256-pinned), ``stamp/inject``
copies it to ``<site>/bin/sculta`` in the task container, and this module calls
it only as a separate process.

Units: Sculta numbers are metres unless the script calls ``units("mm")`` (or
``--unit``); the report header carries ``unit=<u>`` except for metres. ``.obj``
and ``.stl`` exports keep model units, ``.glb`` is scaled to metres.

Report format (``sculta eval``, text mode)::

    OK [21.21ms] parts=2 unit=mm
    - ahu: V=8 F=6 WT=ok NM=0 B=0 g=0 vol=4320000000.000 bbox=[..]..[..] size=[..]
      tags: ...
    query: clearance(ahu, duct): CONTACT (min_dist=0.0000, aabb_gap=[..])
    ERR: line 1: ... (auto-rolled back)

``clearance`` statuses seen: ``CLEAR`` (min_dist > 0), ``CONTACT`` (touching,
min_dist 0) and ``INTERSECTING`` (volumes overlap). Exit codes: 0 ok, 1 script
or I/O error, 2 CLI usage, 3 strict manifold check failed.

Reference: Sculta skill card ``.agents/skills/sculta/SKILL.md`` and ``sculta --help``.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Sequence

SCULTA_VERSION = "0.4.6"
_HERE = Path(__file__).resolve()
UNIT_TO_M = {"m": 1.0, "cm": 0.01, "mm": 0.001, "um": 1e-6, "in": 0.0254, "ft": 0.3048}

_HEADER = re.compile(r"^(OK|ERR)\s*\[([\d.]+)ms\]\s*parts=(\d+)(?:\s+unit=(\w+))?")
_PART = re.compile(r"^- ([^:\s]+): (.*)$")
_VEC = r"\[([-\d.eE+]+),([-\d.eE+]+),([-\d.eE+]+)\]"
_BBOX = re.compile(r"bbox=" + _VEC + r"\.\." + _VEC)
_SIZE = re.compile(r"size=" + _VEC)
_KV = re.compile(r"\b(V|F|WT|NM|B|g|vol)=(\S+)")
_CLEAR = re.compile(r"^clearance\(\s*([^,\s]+)\s*,\s*([^)\s]+)\s*\):\s*([A-Z_]+)\W*?(?:.*?min_dist=([-\d.eE+]+))?")


class ScultaUnavailable(RuntimeError):
    """No Sculta binary was found (see :func:`find_binary`)."""


def host_arch() -> str:
    """``x86_64`` or ``aarch64`` (the release asset names) for this machine."""
    m = platform.machine().lower()
    return {"arm64": "aarch64", "amd64": "x86_64"}.get(m, m)


def _executable(p: str | Path | None) -> str | None:
    if p and os.path.isfile(p) and os.access(p, os.X_OK):
        return str(p)
    return None


def find_binary() -> str | None:
    """Path to the Sculta binary, or ``None``.

    Order: ``$SCULTA_BIN`` (may be a wrapper script), ``<site>/bin/sculta`` (the
    injected toolkit: this file lives at ``<site>/toolkit/engcalc/sculta.py``),
    ``toolkit/bin/<host arch>/sculta`` (downloaded by ``install.sh``), ``sculta`` on ``PATH``.
    """
    return (_executable(os.environ.get("SCULTA_BIN"))
            or _executable(_HERE.parents[2] / "bin" / "sculta")
            or _executable(_HERE.parents[1] / "bin" / host_arch() / "sculta")
            or shutil.which("sculta"))


def _require() -> str:
    exe = find_binary()
    if exe is None:
        raise ScultaUnavailable("sculta binary not found: set SCULTA_BIN, or run install.sh (downloads toolkit/bin/<arch>/sculta)")
    return exe


@dataclass
class ScultaReport:
    """Parsed ``sculta eval`` output. ``ok`` = exit 0, an ``OK`` header and no ``ERR:`` lines.

    ``parts`` maps part name -> ``{wt, nm, genus, vol, bbox: [[min], [max]], size, v, f, b}``
    in model units (``unit``); ``queries`` are the ``query:`` lines without the prefix.
    """

    ok: bool
    ms: float = 0.0
    unit: str = "m"
    parts: dict[str, dict[str, Any]] = field(default_factory=dict)
    queries: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    raw: str = ""
    exit_code: int = 0
    names: dict[str, str] = field(default_factory=dict)  # sculta part name -> caller id (scene bridge)
    warnings: list[str] = field(default_factory=list)  # --critique lint lines, e.g. "lint[WARN|THIN_WALL]: ..."

    @property
    def clearances(self) -> list[dict[str, Any]]:
        """``[{a, b, status, min_dist}]`` from ``clearance(a, b)`` queries (names mapped via ``names``)."""
        out = []
        for q in self.queries:
            m = _CLEAR.match(q)
            if m:
                a, b, status, d = m.groups()
                out.append({"a": self.names.get(a, a), "b": self.names.get(b, b), "status": status,
                            "min_dist": float(d) if d is not None else None})
        return out

    def clearance(self, a: str, b: str) -> dict[str, Any] | None:
        """The clearance result for the pair ``{a, b}`` (either order), or ``None``."""
        for c in self.clearances:
            if {c["a"], c["b"]} == {a, b}:
                return c
        return None

    def summary(self, max_parts: int = 40) -> str:
        head = f"sculta {'OK' if self.ok else 'FAILED'} [{self.ms:.1f} ms] parts={len(self.parts)} unit={self.unit}"
        lines = [head]
        for name, p in list(self.parts.items())[:max_parts]:
            lines.append(f"- {name}: WT={p.get('wt')} NM={p.get('nm')} g={p.get('genus')} vol={p.get('vol')} size={p.get('size')}")
        lines += [f"query: {q}" for q in self.queries]
        lines += [f"ERR: {e}" for e in self.errors]
        lines += self.warnings[:20]
        lines += [f"file: {f}" for f in self.files]
        return "\n".join(lines)


def _num(s: str) -> Any:
    try:
        f = float(s)
    except ValueError:
        return s
    return int(f) if re.fullmatch(r"-?\d+", s) else f


def parse_output(text: str, exit_code: int = 0) -> ScultaReport:
    """Parse ``sculta eval`` text output into a :class:`ScultaReport`."""
    r = ScultaReport(ok=False, raw=text, exit_code=exit_code)
    header_ok = False
    for line in text.splitlines():
        s = line.strip()
        if m := _HEADER.match(s):
            header_ok = m.group(1) == "OK"
            r.ms, r.unit = float(m.group(2)), m.group(4) or "m"
        elif s.startswith("ERR:"):
            r.errors.append(s[4:].strip())
        elif s.startswith("lint["):
            r.warnings.append(s)
        elif s.startswith("query:"):
            r.queries.append(s[6:].strip())
        elif m := _PART.match(line):
            body = m.group(2)
            kv = dict(_KV.findall(body))
            p: dict[str, Any] = {"wt": kv.get("WT"), "nm": _num(kv.get("NM", "0")), "genus": _num(kv.get("g", "0")),
                                 "vol": float(kv["vol"]) if "vol" in kv else None,
                                 "v": _num(kv.get("V", "0")), "f": _num(kv.get("F", "0")), "b": _num(kv.get("B", "0"))}
            if bb := _BBOX.search(body):
                g = [float(x) for x in bb.groups()]
                p["bbox"] = [g[:3], g[3:]]
            if sz := _SIZE.search(body):
                p["size"] = [float(x) for x in sz.groups()]
            r.parts[m.group(1)] = p
    r.ok = header_ok and exit_code == 0 and not r.errors
    return r


def _call(args: Sequence[str], script: str, timeout: float, cwd: str | Path | None) -> tuple[int, str]:
    cwd = os.path.realpath(cwd or os.getcwd())
    env = dict(os.environ, PWD=cwd)  # wrappers (docker shim) mount $PWD
    try:
        p = subprocess.run([_require(), *args], input=script, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)
    except subprocess.TimeoutExpired:
        return 124, f"ERR: sculta timed out after {timeout:.0f}s\n"
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def run(
    script: str, *, out: Sequence[str | Path] = (), render: str | Path | None = None, view: str = "quad",
    size: int | None = None, draw: str | Path | None = None, scene: bool = True, strict: bool = True,
    critique: bool = False, unit: str | None = None, timeout: float = 60, cwd: str | Path | None = None,
) -> ScultaReport:
    """Evaluate a Sculta-Pipe ``script`` and return the parsed report.

    ``out`` lists mesh exports (``.obj .glb .step .stl .3mf``); Sculta keeps only one
    ``--out`` per call, so extra exports run as further calls. ``render`` writes a
    PNG preview (``view`` quad|iso|front|back|left|right|top, ``size`` px), ``draw`` a
    3-view SVG blueprint. ``scene`` exports every named part (``_`` helpers stay
    local). ``unit`` sets the default model unit (a script ``units()`` call wins).
    ``files`` lists the outputs that exist afterwards. Raises :class:`ScultaUnavailable`.
    """
    outs = [os.path.abspath(o) for o in out]
    base = ["eval", "--strict" if strict else "--no-strict"]
    if scene:
        base.append("--scene")
    if critique:
        base.append("--critique")
    if unit:
        base += ["--unit", unit]
    first = list(base)
    if outs:
        first += ["--out", outs[0]]
    if render:
        first += ["--render", os.path.abspath(render), "--view", view]
        if size:
            first += ["--size", str(int(size))]
    if draw:
        first += ["--draw", os.path.abspath(draw)]
    code, text = _call([*first, "-"], script, timeout, cwd)
    report = parse_output(text, code)
    if report.ok:
        for extra in outs[1:]:
            c2, t2 = _call([*base, "--out", extra, "-"], script, timeout, cwd)
            if c2 != 0:
                report.errors.append(f"export {extra} failed: {t2.strip()[:300]}")
                report.ok = False
    wanted = outs + [os.path.abspath(p) for p in (render, draw) if p]
    report.files = [p for p in wanted if os.path.isfile(p)]
    return report


def lint(script: str, *, unit: str | None = None, timeout: float = 60, cwd: str | Path | None = None) -> dict[str, Any]:
    """``sculta lint --json``: ``{clean, findings, contacts: [{a, b, kind, min_distance}]}``."""
    args = ["lint", "--json"] + (["--unit", unit] if unit else []) + ["-"]
    code, text = _call(args, script, timeout, cwd)
    start = text.find("{")
    try:
        return json.loads(text[start:]) if start >= 0 else {"clean": False, "error": text.strip()}
    except ValueError:
        return {"clean": False, "error": text.strip()[:2000], "exit_code": code}


@lru_cache(maxsize=4)
def spec_text(topic: str | None = None) -> str:
    """``sculta spec`` (the ~485-token language card), or "" when Sculta is unavailable."""
    if find_binary() is None:
        return ""
    code, text = _call(["spec"] + (["--topic", topic] if topic else []), "", 30, None)
    return text.strip() if code == 0 else ""


# -- OBJ reading (plain Python, no mesh library) --------------------------------
def _triangulate(poly: list[int], verts: list[tuple[float, float, float]]) -> list[tuple[int, int, int]]:
    """Ear-clip one planar polygon (vertex indices) into triangles; convex fast path."""
    n = len(poly)
    if n == 3:
        return [tuple(poly)]  # type: ignore[list-item]
    pts = [verts[i] for i in poly]
    # Newell normal -> drop the dominant axis and work in 2-D
    nx = sum((pts[i][1] - pts[(i + 1) % n][1]) * (pts[i][2] + pts[(i + 1) % n][2]) for i in range(n))
    ny = sum((pts[i][2] - pts[(i + 1) % n][2]) * (pts[i][0] + pts[(i + 1) % n][0]) for i in range(n))
    nz = sum((pts[i][0] - pts[(i + 1) % n][0]) * (pts[i][1] + pts[(i + 1) % n][1]) for i in range(n))
    ax = max(range(3), key=lambda k: abs((nx, ny, nz)[k]))
    u, v = [k for k in range(3) if k != ax]
    sign = 1.0 if (nx, ny, nz)[ax] >= 0 else -1.0
    if ax == 1:
        sign = -sign  # (z, x) ordering for the y axis keeps orientation consistent
    p2 = [(p[u], p[v]) for p in pts]

    def cross(o: int, a: int, b: int) -> float:
        return sign * ((p2[a][0] - p2[o][0]) * (p2[b][1] - p2[o][1]) - (p2[a][1] - p2[o][1]) * (p2[b][0] - p2[o][0]))

    def inside(p: int, a: int, b: int, c: int) -> bool:
        return cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0

    idx = list(range(n))
    tris: list[tuple[int, int, int]] = []
    guard = 0
    while len(idx) > 3 and guard < 4 * n * n:
        guard += 1
        for k in range(len(idx)):
            a, b, c = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            if cross(a, b, c) <= 1e-15:
                continue  # reflex or degenerate corner
            if any(inside(p, a, b, c) for p in idx if p not in (a, b, c)):
                continue
            tris.append((poly[a], poly[b], poly[c]))
            idx.pop(k)
            break
        else:  # no ear found (numerical trouble): fan the rest
            break
    for k in range(1, len(idx) - 1):
        tris.append((poly[idx[0]], poly[idx[k]], poly[idx[k + 1]]))
    return tris


def read_obj(path: str | Path) -> dict[str, tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]]:
    """Read a (multi-object) Wavefront OBJ: ``{object name: (verts, triangles)}``.

    Indices in the result are 0-based and local to each object (unused vertices
    dropped). Polygon faces are ear-clipped; ``v/vt/vn`` index forms and negative
    indices are accepted. Faces before any ``o``/``g`` line go to object ``"mesh"``.
    """
    verts: list[tuple[float, float, float]] = []
    faces: dict[str, list[tuple[int, int, int]]] = {}
    cur = "mesh"
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            parts = line.split()
            if not parts:
                continue
            tag = parts[0]
            if tag == "v":
                verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif tag in ("o", "g") and len(parts) > 1:
                cur = " ".join(parts[1:])
            elif tag == "f":
                poly = []
                for tok in parts[1:]:
                    i = int(tok.split("/")[0])
                    poly.append(i - 1 if i > 0 else len(verts) + i)
                faces.setdefault(cur, []).extend(_triangulate(poly, verts))
    out = {}
    for name, tris in faces.items():
        remap: dict[int, int] = {}
        local_v: list[tuple[float, float, float]] = []
        local_f = []
        for t in tris:
            row = []
            for i in t:
                if i not in remap:
                    remap[i] = len(local_v)
                    local_v.append(verts[i])
                row.append(remap[i])
            local_f.append(tuple(row))
        out[name] = (local_v, local_f)
    return out


def write_obj(path: str | Path, objects: dict[str, tuple[Sequence[Sequence[float]], Sequence[Sequence[int]]]]) -> Path:
    """Write ``{name: (verts, faces)}`` (0-based triangle indices) as one OBJ file."""
    path = Path(path)
    lines, base = [], 0
    for name, (v, f) in objects.items():
        lines.append(f"o {name}")
        lines += [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in v]
        lines += ["f " + " ".join(str(base + int(i) + 1) for i in tri) for tri in f]
        base += len(v)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
