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
