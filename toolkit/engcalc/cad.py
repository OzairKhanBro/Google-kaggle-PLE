"""CAD/BIM helpers: DXF reading, IFC4 authoring, clash detection, orthogonal routing.

Thin facade re-exporting :mod:`cad_dxf`, :mod:`cad_ifc`, :mod:`cad_clash` and
:mod:`cad_route`. Import from here: ``from toolkit.engcalc.cad import IfcBuilder``.
"""

from toolkit.engcalc.cad_clash import aabb_overlap, clash
from toolkit.engcalc.cad_dxf import dxf_grid_lines, dxf_summary
from toolkit.engcalc.cad_ifc import IfcBuilder, frame_matrix, ifc_summary
from toolkit.engcalc.cad_route import route_orthogonal

__all__ = [
    "IfcBuilder",
    "aabb_overlap",
    "clash",
    "dxf_grid_lines",
    "dxf_summary",
    "frame_matrix",
    "ifc_summary",
    "route_orthogonal",
]
