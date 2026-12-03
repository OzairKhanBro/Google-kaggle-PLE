"""CSV table loaders for :mod:`toolkit.engcalc.electrical` (NEC 2023 tables under ``toolkit/data``).

Every loader is cached and raises :class:`TableLookupError` with a clear message when a table, row or
cell is missing, so a blank cell in a CSV never silently becomes zero. Lines starting with ``#`` are
comments. Conductor sizes are normalised with :func:`normalize_size` (``"#2"``, ``"2 AWG"``, ``"00"``,
``"250 kcmil"`` all accepted); canonical keys are ``"14" .. "4/0"`` and ``"250" .. "2000"`` (kcmil).
"""
from __future__ import annotations

import csv
import re
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

#: Canonical conductor sizes, smallest to largest (NEC Chapter 9 Table 8 order).
SIZES: tuple[str, ...] = ("14", "12", "10", "8", "6", "4", "3", "2", "1", "1/0", "2/0", "3/0", "4/0",
                          "250", "300", "350", "400", "500", "600", "700", "750", "800", "900", "1000",
                          "1250", "1500", "1750", "2000")
_SIZE_INDEX = {s: i for i, s in enumerate(SIZES)}


class TableLookupError(LookupError):
    """A table, row or cell needed for a calculation is missing or not listed in the NEC table."""


def normalize_size(size) -> str:
    """Return the canonical size key for ``"#2"``, ``"2 AWG"``, ``"0"``, ``"00"``, ``"250 kcmil"``, 250, ...

    Raises :class:`TableLookupError` for sizes that are not standard building-wire sizes.
    """
    s = str(size).strip().upper().replace("#", "")
    s = re.sub(r"\s*(AWG|KCMIL|MCM)\s*$", "", s).strip()
    if re.fullmatch(r"0{1,4}", s):            # "0" -> "1/0", "0000" -> "4/0"
        s = f"{len(s)}/0"
    if re.fullmatch(r"\d+(\.0+)?", s):
        s = str(int(float(s)))
    if s not in _SIZE_INDEX:
        raise TableLookupError(f"unknown conductor size {size!r}; expected one of {', '.join(SIZES)}")
    return s


def size_index(size) -> int:
    """Position of ``size`` in :data:`SIZES` (0 = 14 AWG); larger index = larger conductor."""
    return _SIZE_INDEX[normalize_size(size)]


def sizes_from(min_size="14") -> list[str]:
    """Canonical sizes from ``min_size`` upward (inclusive)."""
    return list(SIZES[size_index(min_size):])


@lru_cache(maxsize=None)
def load_table(name: str) -> tuple[dict[str, str], ...]:
    """Load ``toolkit/data/<name>.csv`` as a tuple of row dicts (strings, blanks kept as ``""``)."""
    path = DATA_DIR / f"{name}.csv"
    if not path.exists():
        raise TableLookupError(f"data table {name!r} not found at {path}")
    with path.open(newline="") as f:
        rows = [r for r in csv.DictReader(line for line in f if not line.startswith("#"))]
    if not rows:
        raise TableLookupError(f"data table {name!r} at {path} is empty")
    return tuple({k.strip(): (v or "").strip() for k, v in r.items()} for r in rows)


def cell(row: dict[str, str], col: str, table: str, what: str = "") -> float:
    """Numeric value of ``row[col]``; raises :class:`TableLookupError` if the column or cell is blank."""
    if col not in row:
        raise TableLookupError(f"table {table!r} has no column {col!r} (have {list(row)})")
    v = row[col]
    if v == "":
        raise TableLookupError(f"table {table!r}: no value for {what or col} (cell is blank / not listed)")
    return float(v)


def row_by_size(table: str, size, key: str = "size") -> dict[str, str]:
    """Row of ``table`` whose ``key`` column equals the normalised ``size``."""
    s = normalize_size(size)
    for r in load_table(table):
        if r.get(key, "") == s:
            return r
    raise TableLookupError(f"table {table!r} has no row for size {s}")


def material_key(material: str) -> str:
    """``"cu"`` or ``"al"`` from common spellings (copper, Cu, aluminum, Al, aluminium)."""
    m = str(material).strip().lower()
    if m in ("cu", "copper"):
        return "cu"
    if m in ("al", "aluminum", "aluminium", "alum"):
        return "al"
    raise TableLookupError(f"unknown conductor material {material!r}; use 'cu' or 'al'")


def is_placeholder(row: dict[str, str]) -> bool:
    return row.get("placeholder", "").lower() in ("yes", "true", "1")
