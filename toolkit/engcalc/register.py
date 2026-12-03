"""Constraint register: schema plus xlsx / markdown exporters.

Columns (spec 3.3.1): ID, Requirement, Source, Required, Provided, Status, Evidence.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, fields
from pathlib import Path

HEADERS = ["ID", "Requirement", "Source", "Required", "Provided", "Status", "Evidence"]


@dataclass
class Row:
    id: str = ""
    requirement: str = ""
    source: str = ""
    required: str = ""
    provided: str = ""
    status: str = ""
    evidence: str = ""

    def cells(self) -> list[str]:
        return [getattr(self, f.name) for f in fields(self)]


def _s(v) -> str:
    return "" if v is None else str(v)


class Register:
    """An ordered list of constraint rows."""

    def __init__(self, rows: list[Row] | None = None):
        self.rows: list[Row] = list(rows or [])

    def add(self, id, requirement="", source="", required="", provided="", status="", evidence="") -> Row:
        """Append a row (all values coerced to str) and return it."""
        row = Row(*(_s(v) for v in (id, requirement, source, required, provided, status, evidence)))
        self.rows.append(row)
        return row

    @classmethod
    def from_ledger(cls, ledger) -> "Register":
        """Build from a JSON string, a path to a JSON file, or an already-parsed list/dict.

        Accepts a list of row dicts or ``{"rows": [...]}``; keys are the lower-case field names.
        """
        if isinstance(ledger, Path) or (isinstance(ledger, str) and not ledger.lstrip().startswith(("[", "{"))):
            ledger = json.loads(Path(ledger).read_text())
        elif isinstance(ledger, str):
            ledger = json.loads(ledger)
        if isinstance(ledger, dict):
            ledger = ledger.get("rows", [])
        names = [f.name for f in fields(Row)]
        reg = cls()
        for item in ledger:
            reg.rows.append(Row(**{n: _s(item.get(n)) for n in names}))
        return reg

    def to_xlsx(self, path) -> Path:
        """Write the register to an xlsx file with a header row."""
        from openpyxl import Workbook
        from openpyxl.styles import Font

        wb = Workbook()
        ws = wb.active
        ws.title = "Register"
        ws.append(HEADERS)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in self.rows:
            ws.append(r.cells())
        for col, w in zip("ABCDEFG", (8, 50, 24, 16, 16, 10, 40)):
            ws.column_dimensions[col].width = w
        wb.save(path)
        return Path(path)

    def to_md(self) -> str:
        """Render as a GitHub-flavoured markdown table."""
        def esc(x: str) -> str:
            return x.replace("|", "\\|").replace("\n", " ")

        lines = ["| " + " | ".join(HEADERS) + " |", "|" + "|".join("---" for _ in HEADERS) + "|"]
        lines += ["| " + " | ".join(esc(c) for c in r.cells()) + " |" for r in self.rows]
        return "\n".join(lines)
