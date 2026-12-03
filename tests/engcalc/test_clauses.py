"""Clause index: extraction families, find ranking, and drift guard for the committed clauses.json."""
import json
import re
from pathlib import Path

import pytest

from toolkit.engcalc import clauses

ROOT = Path(__file__).resolve().parents[2]
PLAYBOOKS = ROOT / "toolkit" / "playbooks"


def ids(text):
    return [c[0] for c in clauses.extract(text)]


@pytest.mark.parametrize("text,expected", [
    ("ASCE 7-22 §12.8-2", "ASCE 7 12.8-2"),
    ("ASCE 7 Table 12.2-1", "ASCE 7 Table 12.2-1"),
    ("NEC 2023 310.16", "NEC 310.16"),
    ("NEC 705.12(B)(3)(2)", "NEC 705.12(B)(3)(2)"),
    ("ACI 318-19 22.5.5.1", "ACI 318 22.5.5.1"),
    ("AISC 360-22 F2", "AISC 360 F2"),
    ("IBC 2021 1806", "IBC 1806"),
    ("ASHRAE 90.1-2022 6.5.1", "ASHRAE 90.1 6.5.1"),
    ("ASHRAE 62.1", "ASHRAE 62.1"),
    ("NFPA 13", "NFPA 13"),
    ("NFPA 92", "NFPA 92"),
    ("IEEE 1547", "IEEE 1547"),
    ("IEEE 1584-2018", "IEEE 1584"),
    ("ASTM E119", "ASTM E119"),
    ("OSHA 29 CFR 1926", "OSHA 1926"),
    ("IMC 2021 §603", "IMC 603"),
])
def test_families(text, expected):
    assert expected in ids(text)


def test_lists_and_parenthetical_noise():
    got = ids("NEC 2023: 110.14(C) (termination), 210.19/210.20 (branch), Table 310.16, 430.22–430.24 "
              "(a ratio of 2.5 in. is not a clause)")
    assert {"NEC 110.14(C)", "NEC 210.19", "NEC 210.20", "NEC Table 310.16", "NEC 430.22",
            "NEC 430.24"} <= set(got)
    assert "NEC 2.5" not in got
    assert ids("Das Eq. 3.5 and Chow 1959 Eq. 5-7") == []


def test_find_exact_then_tokens():
    top = clauses.find("NEC 2023 310.16", k=3)
    assert top[0]["clause_id"] in ("NEC 310.16", "NEC Table 310.16")
    assert top[0]["functions"] and top[0]["playbooks"] is not None
    hits = clauses.find("ambient temperature correction ampacity", k=10)
    assert any("electrical.ambient_correction_factor" in h["functions"] for h in hits)
    assert clauses.find("ASHRAE 62.1", k=3)[0]["standard"] == "ASHRAE 62.1"
    assert clauses.find("zzzz nonsense", k=5) == []


def test_clause_find_returns_functions_and_playbooks():
    hit = next(h for h in clauses.find("NEC 310.16", k=5) if h["clause_id"] == "NEC Table 310.16")
    assert "electrical.ampacity_table" in hit["functions"]
    assert "lv-cable-sizing" in hit["playbooks"]
    rows = clauses.find("diaphragm shear", k=10)
    assert any(r["clause_id"].startswith("ASCE 7 12.10") and "lateral-load-path" in r["playbooks"] for r in rows)
    assert any("structural.flexible_diaphragm_reactions" in r["functions"] for r in rows)
    assert len(clauses.find("diaphragm", k=2)) <= 2


def test_every_playbook_clause_resolves():
    for pb in sorted(PLAYBOOKS.glob("*.md")):
        if pb.name == "INDEX.md":
            continue
        sec = clauses.codes_section(pb.read_text(encoding="utf-8"))
        for cid, *_ in clauses.extract(sec):
            row = [r for r in clauses.load() if r["clause_id"] == cid]
            assert row and pb.stem in row[0]["playbooks"], (pb.stem, cid)


def test_committed_index_matches_regeneration():
    from tools import build_clause_index

    committed = json.loads((ROOT / "toolkit" / "data" / "clauses.json").read_text(encoding="utf-8"))
    fresh = build_clause_index.build()
    assert [r["clause_id"] for r in committed] == [r["clause_id"] for r in fresh], (
        "clauses.json is stale: run `python tools/build_clause_index.py`")
    assert committed == fresh
    for r in committed:
        assert set(r) == {"clause_id", "standard", "topic", "functions", "playbooks"}
        assert re.match(r"\S", r["clause_id"]) and (r["functions"] or r["playbooks"])
