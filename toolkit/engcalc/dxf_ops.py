"""DXF revision operations (ezdxf) applied from a JSON op list, plus a before/after diff.

Ops (dicts with ``"op"``; coordinates in drawing units, entities addressed by DXF handle
as listed by :func:`list_entities`)::

    {"op": "add_text", "layer": str, "x": f, "y": f, "text": str, "height"?: f (default 2.5)}
    {"op": "add_line", "layer": str, "start": [x, y], "end": [x, y]}
    {"op": "move_entity", "handle": str, "dx": f, "dy": f}
    {"op": "change_layer", "handle": str, "layer": str}
    {"op": "replace_text", "handle": str, "text": str}          # TEXT / MTEXT
    {"op": "delete_entity", "handle": str}

Missing layers are created. Bad ops are collected in ``OpsReport.errors`` instead of
raising, and the output file is always written so the caller can inspect it.
:func:`diff` compares two files by entity handle (handles survive save/reload).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import ezdxf

from toolkit.engcalc._fonts import ensure_ezdxf_fonts

ensure_ezdxf_fonts()

_OPS = ("add_text", "add_line", "move_entity", "change_layer", "replace_text", "delete_entity")


@dataclass
class OpsReport:
    """Outcome of :func:`apply_ops`; ``ok`` means every op applied."""

    path: str
    applied: int
    errors: list[str] = field(default_factory=list)
    counts_before: dict[str, dict[str, int]] = field(default_factory=dict)
    counts_after: dict[str, dict[str, int]] = field(default_factory=dict)
    results: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def summary(self) -> str:
        lines = [f"{self.path}: {self.applied} op(s) applied, {len(self.errors)} error(s)"]
        lines += [f"  error: {e}" for e in self.errors]
        for layer in sorted(set(self.counts_before) | set(self.counts_after)):
            b, a = self.counts_before.get(layer, {}), self.counts_after.get(layer, {})
            if a != b:
                kinds = sorted(set(a) | set(b))
                lines.append(f"  layer {layer}: " + ", ".join(f"{k} {b.get(k, 0)}->{a.get(k, 0)}" for k in kinds if a.get(k, 0) != b.get(k, 0)))
        return "\n".join(lines)


def _anchor(e: Any) -> tuple[float, float] | None:
    """Representative point of an entity (insert / start / center / first vertex)."""
    t = e.dxftype()
    try:
        if t in ("TEXT", "MTEXT", "INSERT", "ATTRIB", "ATTDEF"):
            p = e.dxf.insert
        elif t == "LINE":
            p = e.dxf.start
        elif t in ("CIRCLE", "ARC", "ELLIPSE"):
            p = e.dxf.center
        elif t == "LWPOLYLINE":
            pts = list(e.get_points("xy"))
            return (float(pts[0][0]), float(pts[0][1])) if pts else None
        elif t == "POLYLINE":
            v = list(e.vertices)
            return (float(v[0].dxf.location.x), float(v[0].dxf.location.y)) if v else None
        elif t == "POINT":
            p = e.dxf.location
        else:
            return None
        return (float(p.x), float(p.y))
    except Exception:
        return None


def _text_of(e: Any) -> str | None:
    t = e.dxftype()
    if t in ("TEXT", "ATTRIB", "ATTDEF"):
        return e.dxf.text
    if t == "MTEXT":
        return e.plain_text()
    return None


def _entity_record(e: Any) -> dict[str, Any]:
    rec: dict[str, Any] = {"handle": e.dxf.handle, "type": e.dxftype(), "layer": e.dxf.layer}
    a = _anchor(e)
    if a is not None:
        rec["x"], rec["y"] = a
    txt = _text_of(e)
    if txt is not None:
        rec["text"] = txt
    return rec


def list_entities(path: str | Path) -> list[dict[str, Any]]:
    """Model-space entities as ``{handle, type, layer, x?, y?, text?}`` (the handles ops refer to)."""
    doc = ezdxf.readfile(str(path))
    return [_entity_record(e) for e in doc.modelspace()]


def layer_counts(doc_or_path: Any) -> dict[str, dict[str, int]]:
    """``{layer: {dxftype: count}}`` for model space."""
    doc = ezdxf.readfile(str(doc_or_path)) if isinstance(doc_or_path, (str, Path)) else doc_or_path
    out: dict[str, dict[str, int]] = {}
    for e in doc.modelspace():
        d = out.setdefault(e.dxf.layer, {})
        d[e.dxftype()] = d.get(e.dxftype(), 0) + 1
    return out


def _ensure_layer(doc: Any, name: str) -> None:
    if name and name not in doc.layers:
        doc.layers.add(name)


def _get(doc: Any, msp: Any, handle: str) -> Any:
    try:
        e = doc.entitydb[handle]
    except KeyError:
        raise KeyError(f"no entity with handle {handle!r}") from None
    if e.dxf.owner != msp.layout_key:
        raise KeyError(f"entity {handle!r} is not in model space")
    return e


def _apply_one(doc: Any, msp: Any, op: dict[str, Any]) -> dict[str, Any]:
    kind = op.get("op")
    if kind == "add_text":
        _ensure_layer(doc, op["layer"])
        e = msp.add_text(str(op["text"]), height=float(op.get("height", 2.5)), dxfattribs={"layer": op["layer"]})
        e.set_placement((float(op["x"]), float(op["y"])))
        return {"op": kind, "handle": e.dxf.handle}
    if kind == "add_line":
        _ensure_layer(doc, op["layer"])
        e = msp.add_line(tuple(map(float, op["start"])), tuple(map(float, op["end"])), dxfattribs={"layer": op["layer"]})
        return {"op": kind, "handle": e.dxf.handle}
    if kind == "move_entity":
        e = _get(doc, msp, op["handle"])
        e.translate(float(op["dx"]), float(op["dy"]), 0.0)
        return {"op": kind, "handle": op["handle"]}
    if kind == "change_layer":
        e = _get(doc, msp, op["handle"])
        _ensure_layer(doc, op["layer"])
        old = e.dxf.layer
        e.dxf.layer = op["layer"]
        return {"op": kind, "handle": op["handle"], "old": old}
    if kind == "replace_text":
        e = _get(doc, msp, op["handle"])
        old = _text_of(e)
        if old is None:
            raise ValueError(f"entity {op['handle']!r} is a {e.dxftype()}, not text")
        if e.dxftype() == "MTEXT":
            e.text = str(op["text"])
        else:
            e.dxf.text = str(op["text"])
        return {"op": kind, "handle": op["handle"], "old": old}
    if kind == "delete_entity":
        e = _get(doc, msp, op["handle"])
        msp.delete_entity(e)
        return {"op": kind, "handle": op["handle"]}
    raise ValueError(f"unknown op {kind!r}; expected one of {', '.join(_OPS)}")


def apply_ops(dxf_in: str | Path, ops: list[dict[str, Any]], dxf_out: str | Path) -> OpsReport:
    """Apply ``ops`` to ``dxf_in`` and write ``dxf_out``; re-open the result to count entities per layer."""
    doc = ezdxf.readfile(str(dxf_in))
    msp = doc.modelspace()
    report = OpsReport(str(dxf_out), 0, counts_before=layer_counts(doc))
    for i, op in enumerate(ops):
        try:
            report.results.append(_apply_one(doc, msp, op))
            report.applied += 1
        except Exception as exc:
            report.errors.append(f"op {i} ({op.get('op')!r}): {exc}")
    doc.saveas(str(dxf_out))
    report.counts_after = layer_counts(dxf_out)
    return report


def diff(dxf_a: str | Path, dxf_b: str | Path, tol: float = 1e-6) -> dict[str, Any]:
    """Entity-level differences between two DXF files, keyed by handle.

    Returns ``{added, removed, text_changes, layer_changes, moved, counts_a, counts_b, summary}``.
    """
    a = {r["handle"]: r for r in list_entities(dxf_a)}
    b = {r["handle"]: r for r in list_entities(dxf_b)}
    added = [b[h] for h in b if h not in a]
    removed = [a[h] for h in a if h not in b]
    text_changes, layer_changes, moved = [], [], []
    for h in a:
        if h not in b:
            continue
        ra, rb = a[h], b[h]
        if ra.get("text") != rb.get("text"):
            text_changes.append({"handle": h, "old": ra.get("text"), "new": rb.get("text")})
        if ra["layer"] != rb["layer"]:
            layer_changes.append({"handle": h, "old": ra["layer"], "new": rb["layer"]})
        if "x" in ra and "x" in rb:
            dx, dy = rb["x"] - ra["x"], rb["y"] - ra["y"]
            if abs(dx) > tol or abs(dy) > tol:
                moved.append({"handle": h, "type": ra["type"], "dx": dx, "dy": dy})
    lines = [f"added {len(added)}, removed {len(removed)}, text changes {len(text_changes)}, layer changes {len(layer_changes)}, moved {len(moved)}"]
    lines += [f"  + {r['type']} on {r['layer']}" + (f": {r['text']!r}" if "text" in r else "") for r in added]
    lines += [f"  - {r['type']} on {r['layer']}" + (f": {r['text']!r}" if "text" in r else "") for r in removed]
    lines += [f"  ~ text {c['handle']}: {c['old']!r} -> {c['new']!r}" for c in text_changes]
    lines += [f"  ~ layer {c['handle']}: {c['old']} -> {c['new']}" for c in layer_changes]
    lines += [f"  ~ moved {m['type']} {m['handle']}: dx {m['dx']:g}, dy {m['dy']:g}" for m in moved]
    return {"added": added, "removed": removed, "text_changes": text_changes, "layer_changes": layer_changes,
            "moved": moved, "counts_a": layer_counts(dxf_a), "counts_b": layer_counts(dxf_b), "summary": "\n".join(lines)}
