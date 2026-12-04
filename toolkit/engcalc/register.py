"""Constraint register: the one requirement schema plus xlsx / markdown exporters.

`Requirement` is the canonical row shared by the harness ledger (`stamp.ledger`)
and the grader-facing register (spec 3.3.1, plan B1b). `Row` is the thin
7-column view of a requirement: ID, Requirement, Source, Required, Provided,
Status, Evidence (`Source` renders as ``file p.N §clause``).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

HEADERS = ["ID", "Requirement", "Source", "Required", "Provided", "Status", "Evidence"]
KINDS = ("numeric", "presence", "clause", "scope")
STATUSES = ("open", "met", "violated", "n/a")
CHECK_MODES = ("python", "manual", "n/a")
_TRUE = ("1", "true", "yes", "on", "hard")


def _s(v) -> str:
    return "" if v is None else str(v)


def _bool(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in _TRUE
    return bool(v)


def _source(v) -> dict[str, str]:
    """``{file, page, clause}`` from a dict, a plain string (file only) or nothing."""
    if isinstance(v, dict):
        return {k: _s(v.get(k)).strip() for k in ("file", "page", "clause")}
    return {"file": _s(v).strip(), "page": "", "clause": ""}


def _check(v, code=None) -> dict[str, Any]:
    """``{mode, code, last_run}`` from a dict or a mode string; `code` is the legacy `check_code`."""
    if isinstance(v, dict):
        mode, code, last = v.get("mode"), v.get("code", code), v.get("last_run")
    else:
        mode, last = v, None
    code = _s(code) or None
    mode = _s(mode).strip().lower() or ("python" if code else "manual")
    return {"mode": mode if mode in CHECK_MODES else "manual", "code": code, "last_run": _s(last) or None}


@dataclass
class Requirement:
    """One requirement row (plan A5/B1b field set).

    kind: numeric (a value against a limit), presence (something must exist),
    clause (a code clause must be followed), scope (what must not change).
    check.mode: python (``check.code`` prints ``RESULT: met|violated``),
    manual, n/a. status: open | met | violated | n/a.
    """

    id: str = ""
    requirement: str = ""
    kind: str = "numeric"
    hard: bool = False
    source: dict[str, str] = field(default_factory=lambda: {"file": "", "page": "", "clause": ""})
    required: str = ""
    provided: str = ""
    unit: str = ""
    check: dict[str, Any] = field(default_factory=lambda: {"mode": "manual", "code": None, "last_run": None})
    status: str = "open"
    evidence: str = ""
    deliverable: str = ""

    def __post_init__(self) -> None:
        self.source = _source(self.source)
        self.check = _check(self.check)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "requirement": self.requirement, "kind": self.kind, "hard": self.hard,
            "source": dict(self.source), "required": self.required, "provided": self.provided,
            "unit": self.unit, "check": dict(self.check), "status": self.status, "evidence": self.evidence,
            "deliverable": self.deliverable,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Requirement":
        """Builds a requirement; lenient about legacy keys (`text`, `check_code`, scalar source/check)."""
        kind = _s(d.get("kind")).strip().lower()
        status = _s(d.get("status")).strip().lower()
        return cls(
            id=_s(d.get("id")).strip(),
            requirement=_s(d.get("requirement") if d.get("requirement") is not None else d.get("text")).strip(),
            kind=kind if kind in KINDS else "numeric",
            hard=_bool(d.get("hard", False)),
            source=_source(d.get("source")),
            required=_s(d.get("required")),
            provided=_s(d.get("provided")),
            unit=_s(d.get("unit")),
            check=_check(d.get("check"), d.get("check_code")),
            status=status if status in STATUSES else "open",
            evidence=_s(d.get("evidence")),
            deliverable=_s(d.get("deliverable")),
        )

    # Legacy mapping view (harness code written against the pre-B1b dict rows):
    # `text` -> requirement, `source` -> rendered source text, `check` -> check mode,
    # `check_code` -> check code; any other key is the attribute of that name.
    _ALIASES = {"text": "requirement"}

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def __getitem__(self, key: str) -> Any:
        if key == "source":
            return self.source_text()
        if key == "check":
            return self.check.get("mode")
        if key == "check_code":
            return self.check.get("code")
        name = self._ALIASES.get(key, key)
        if name in {f.name for f in fields(self)}:
            return getattr(self, name)
        raise KeyError(key)

    def source_text(self) -> str:
        """``file p.N §clause`` with the empty parts left out."""
        src = self.source or {}
        parts = [_s(src.get("file")).strip()]
        if _s(src.get("page")).strip():
            parts.append(f"p.{_s(src.get('page')).strip()}")
        if _s(src.get("clause")).strip():
            parts.append(f"§{_s(src.get('clause')).strip()}")
        return " ".join(p for p in parts if p)


@dataclass
class Row:
    """The 7 grader-facing columns of a requirement."""

    id: str = ""
    requirement: str = ""
    source: str = ""
    required: str = ""
    provided: str = ""
    status: str = ""
    evidence: str = ""

    @classmethod
    def from_requirement(cls, req: Requirement) -> "Row":
        return cls(req.id, req.requirement, req.source_text(), req.required, req.provided, req.status, req.evidence)

    def cells(self) -> list[str]:
        return [getattr(self, f.name) for f in fields(self)]


def _is_requirement_dict(item: dict) -> bool:
    return isinstance(item.get("source"), dict) or isinstance(item.get("check"), dict) or "deliverable" in item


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
    def from_requirements(cls, reqs: list[Requirement]) -> "Register":
        """The view of a list of `Requirement` rows (what `stamp.ledger.Ledger` holds)."""
        return cls([Row.from_requirement(r) for r in reqs])

    @classmethod
    def from_ledger(cls, ledger) -> "Register":
        """Build from a JSON string, a path to a JSON file, or an already-parsed list/dict.

        Accepts a list of `Requirement` dicts (the persisted harness ledger), a list of
        legacy 7-column row dicts, or ``{"rows": [...]}`` around either.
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
            if isinstance(item, Requirement):
                reg.rows.append(Row.from_requirement(item))
            elif _is_requirement_dict(item):
                reg.rows.append(Row.from_requirement(Requirement.from_dict(item)))
            else:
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
