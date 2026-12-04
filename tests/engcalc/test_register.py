import json

import openpyxl

from toolkit.engcalc.register import HEADERS, Register


def make():
    r = Register()
    r.add("R1", "Footing bearing <= 3 ksf", "ACI 318-19 22.2", "3.0 ksf", "2.4 ksf", "PASS", "calc p.4")
    r.add("R2", "Drift | limit", "ASCE 7 12.12.1", "0.020", "0.025", "FAIL", "")
    return r


def test_xlsx_header_and_rows(tmp_path):
    p = tmp_path / "reg.xlsx"
    make().to_xlsx(p)
    ws = openpyxl.load_workbook(p).active
    assert [c.value for c in ws[1]] == ["ID", "Requirement", "Source", "Required", "Provided", "Status", "Evidence"]
    assert HEADERS == [c.value for c in ws[1]]
    assert ws.max_row == 3
    assert ws["A3"].value == "R2"


def test_md_table():
    md = make().to_md()
    lines = md.splitlines()
    assert lines[0].startswith("| ID | Requirement | Source |")
    assert set(lines[1].replace("|", "").strip()) <= {"-", " "}
    assert "Drift \\| limit" in md
    assert len(lines) == 4


def test_from_ledger_list_and_dict(tmp_path):
    rows = [{"id": "A", "requirement": "x", "source": "s", "required": 1, "provided": 2,
             "status": "PASS", "evidence": "e"}, {"id": "B", "requirement": "y"}]
    r = Register.from_ledger(json.dumps(rows))
    assert len(r.rows) == 2 and r.rows[0].provided == "2" and r.rows[1].status == ""
    r2 = Register.from_ledger(json.dumps({"rows": rows}))
    assert len(r2.rows) == 2
    p = tmp_path / "l.json"
    p.write_text(json.dumps(rows))
    assert len(Register.from_ledger(p).rows) == 2


def test_requirement_roundtrip_json_xlsx(tmp_path):
    """One schema for the harness ledger and the grader-facing register (plan B1b)."""
    from toolkit.engcalc.register import Requirement, Row

    req = Requirement(
        id="H1", requirement="Footing bearing <= 3000 psf", kind="numeric", hard=True,
        source={"file": "geotech.pdf", "page": 4, "clause": "4.2"}, required="3000", provided="2850",
        unit="psf", check={"mode": "python", "code": "print('RESULT: met')", "last_run": None},
        status="met", evidence="q = 2850 psf (calc.py)", deliverable="/app/output/calc.xlsx",
    )
    d = req.to_dict()
    assert set(d) == {"id", "requirement", "kind", "hard", "source", "required", "provided", "unit", "check",
                      "status", "evidence", "deliverable"}
    assert Requirement.from_dict(json.loads(json.dumps(d))) == req
    assert req.source_text() == "geotech.pdf p.4 §4.2"
    # lenient from_dict: legacy ledger keys and scalar source/check
    legacy = Requirement.from_dict({"id": "L", "text": "x <= 1", "source": "spec.pdf p.2", "hard": "yes",
                                    "check": "python", "check_code": "print('RESULT: met')"})
    assert legacy.requirement == "x <= 1" and legacy.hard is True
    assert legacy.source == {"file": "spec.pdf p.2", "page": "", "clause": ""}
    assert legacy.check["mode"] == "python" and legacy.check["code"] == "print('RESULT: met')"
    assert legacy.status == "open" and legacy.kind == "numeric"
    # the Row view keeps the 7 grader-facing columns and the xlsx header
    row = Row.from_requirement(req)
    assert row.cells() == ["H1", "Footing bearing <= 3000 psf", "geotech.pdf p.4 §4.2", "3000", "2850", "met",
                           "q = 2850 psf (calc.py)"]
    reg = Register.from_requirements([req, legacy])
    p = tmp_path / "reg.xlsx"
    reg.to_xlsx(p)
    ws = openpyxl.load_workbook(p).active
    assert [c.value for c in ws[1]] == HEADERS
    assert [c.value for c in ws[2]] == row.cells()
    assert ws["C3"].value == "spec.pdf p.2" and ws["F3"].value == "open"
    # from_ledger accepts Requirement dicts (the persisted ledger) as well as legacy rows
    reg2 = Register.from_ledger(json.dumps([req.to_dict(), legacy.to_dict()]))
    assert [r.cells() for r in reg2.rows] == [r.cells() for r in reg.rows]
