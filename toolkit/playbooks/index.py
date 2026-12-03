"""Parse INDEX.md into rows so the planner can filter playbooks by taxonomy.

Row keys: name, discipline, deliverable type, input modality, when to load. The deliverable-type and
input-modality cells may hold several comma-separated values.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

INDEX_PATH = Path(__file__).resolve().parent / "INDEX.md"
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")


@lru_cache(maxsize=1)
def _parse() -> tuple[dict, ...]:
    header: list[str] | None = None
    out: list[dict] = []
    for line in INDEX_PATH.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if header is None:
            header = cells
        elif not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
            cells[0] = _LINK.sub(r"\1", cells[0])
            out.append(dict(zip(header, cells)))
    return tuple(out)


def rows() -> list[dict]:
    """All playbook rows, in INDEX.md order (fresh dict copies)."""
    return [dict(r) for r in _parse()]


def _has(cell: str, wanted: str) -> bool:
    return wanted.strip().lower() in {x.strip().lower() for x in cell.split(",")}


def filter(kind: str | None = None, discipline: str | None = None) -> list[dict]:  # noqa: A001
    """Rows whose deliverable type includes `kind` and whose discipline is `discipline` or `general`.

    `None` leaves that axis unfiltered. General playbooks (register, memo, revision package) apply to
    every discipline, so they are kept when a discipline is given.
    """
    out = []
    for r in rows():
        if kind and not _has(r["deliverable type"], kind):
            continue
        if discipline and r["discipline"] != discipline.strip().lower() and r["discipline"] != "general":
            continue
        out.append(r)
    return out
