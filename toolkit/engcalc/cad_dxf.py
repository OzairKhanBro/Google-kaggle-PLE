"""DXF reading helpers (ezdxf): layer/entity summary, annotation text, grid lines.

Coordinates are returned in drawing units (whatever ``$INSUNITS`` says; see
``dxf_summary()["insunits"]``: 1 = inches, 4 = mm, 6 = m, 0 = unitless).
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import ezdxf
from ezdxf import bbox

from toolkit.engcalc._fonts import ensure_ezdxf_fonts

ensure_ezdxf_fonts()

_GRID_LAYER = re.compile(r"grid|axis|col.?line", re.IGNORECASE)
_GRID_LABEL = re.compile(r"^[A-Z]{1,2}$|^[0-9]{1,3}$|^[A-Z]{1,2}\.?[0-9]{1,2}$|^[0-9]{1,2}\.?[0-9]$")


def _text_entities(msp: Any) -> list[tuple[str, str, float, float]]:
    out = []
    for e in msp:
        kind = e.dxftype()
        if kind == "TEXT":
            p = e.dxf.insert
            out.append((e.dxf.layer, e.dxf.text.strip(), float(p.x), float(p.y)))
        elif kind == "MTEXT":
            p = e.dxf.insert
            out.append((e.dxf.layer, e.plain_text().strip(), float(p.x), float(p.y)))
    return out


def dxf_summary(path: str | Path) -> dict[str, Any]:
    """Layers, entity counts by type, model-space extents and all text with insertion points.

    Returns ``{"layers": [...], "counts": {dxftype: n}, "extents": (xmin, ymin, xmax, ymax) | None,
    "texts": [(layer, text, x, y)], "insunits": int, "version": str}``.
    """
    doc = ezdxf.readfile(str(path))
    msp = doc.modelspace()
    counts: dict[str, int] = {}
    for e in msp:
        counts[e.dxftype()] = counts.get(e.dxftype(), 0) + 1
    ext = bbox.extents(msp)
    extents = (float(ext.extmin.x), float(ext.extmin.y), float(ext.extmax.x), float(ext.extmax.y)) if ext.has_data else None
    return {
        "layers": sorted(layer.dxf.name for layer in doc.layers),
        "counts": dict(sorted(counts.items())),
        "extents": extents,
        "texts": _text_entities(msp),
        "insunits": int(doc.header.get("$INSUNITS", 0)),
        "version": doc.dxfversion,
    }


def dxf_grid_lines(path: str | Path, layer_pattern: str | None = None) -> list[tuple[str, float, float, float, float]]:
    """Extract labelled grid lines as ``[(label, x0, y0, x1, y1)]``.

    Candidate lines are LINE entities on layers matching ``layer_pattern``
    (default: ``grid|axis|col?line``, case-insensitive); if no layer matches,
    every LINE is a candidate. The label is the nearest short text (``A``,
    ``B1``, ``12``...) to either endpoint within max(10 % of the line length,
    1 % of the drawing extent). Unlabelled lines are skipped; labels are
    unique (closest line wins).
    """
    doc = ezdxf.readfile(str(path))
    msp = doc.modelspace()
    pat = re.compile(layer_pattern, re.IGNORECASE) if layer_pattern else _GRID_LAYER
    lines = [e for e in msp if e.dxftype() == "LINE"]
    on_layer = [e for e in lines if pat.search(e.dxf.layer)]
    cands = on_layer or lines
    labels = [(t, x, y) for _, t, x, y in _text_entities(msp) if _GRID_LABEL.match(t.upper())]
    ext = bbox.extents(msp)
    diag = math.hypot(ext.extmax.x - ext.extmin.x, ext.extmax.y - ext.extmin.y) if ext.has_data else 0.0
    best: dict[str, tuple[float, tuple[float, float, float, float]]] = {}
    for e in cands:
        s, t = e.dxf.start, e.dxf.end
        seg = (float(s.x), float(s.y), float(t.x), float(t.y))
        length = math.hypot(seg[2] - seg[0], seg[3] - seg[1])
        radius = max(0.1 * length, 0.01 * diag)
        nearest: tuple[float, str] | None = None
        for text, x, y in labels:
            d = min(math.hypot(x - seg[0], y - seg[1]), math.hypot(x - seg[2], y - seg[3]))
            if d <= radius and (nearest is None or d < nearest[0]):
                nearest = (d, text)
        if nearest is None:
            continue
        d, label = nearest
        if label not in best or d < best[label][0]:
            best[label] = (d, seg)
    return [(label, *seg) for label, (_, seg) in best.items()]
