"""Structural checks on toolkit/playbooks: INDEX coverage, length, required sections."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

PLAYBOOK_DIR = Path(__file__).resolve().parents[1] / "toolkit" / "playbooks"
INDEX = PLAYBOOK_DIR / "INDEX.md"
MAX_WORDS = 1200
REQUIRED_SECTIONS = [
    "## When to use",
    "## Workflow",
    "## Codes and clauses",
    "## Quantities to compute",
    "## Common agent errors",
    "## Verifier checklist",
    "## Toolkit",
]
EXPECTED_NAMES = {
    "lateral-load-path", "footing-design-and-settlement", "shoring-and-groundwater",
    "earthwork-acceptance", "spillway-hydraulics", "lv-cable-sizing", "mv-conveyance",
    "interconnection-review", "device-takeoff", "division-26-specs", "hvac-lcc",
    "piping-flush-mop", "fire-cfd-review", "mep-routing-ifc", "site-model-ifc",
    "drawing-revision-package", "constraint-register", "memo-writing", "3d-modeling-sculta",
    "3d-rendering-bob",
}


def _playbooks() -> list[Path]:
    return sorted(p for p in PLAYBOOK_DIR.glob("*.md") if p.name != "INDEX.md")


def test_expected_playbooks_exist():
    assert {p.stem for p in _playbooks()} == EXPECTED_NAMES


def test_index_matches_files():
    text = INDEX.read_text(encoding="utf-8")
    listed = set(re.findall(r"\(([a-z0-9-]+)\.md\)", text))
    on_disk = {p.stem for p in _playbooks()}
    assert listed == on_disk, f"missing from INDEX: {on_disk - listed}; stale in INDEX: {listed - on_disk}"


@pytest.mark.parametrize("path", _playbooks(), ids=lambda p: p.stem)
def test_playbook_length(path: Path):
    words = len(path.read_text(encoding="utf-8").split())
    assert words <= MAX_WORDS, f"{path.name} has {words} words (> {MAX_WORDS})"


@pytest.mark.parametrize("path", _playbooks(), ids=lambda p: p.stem)
def test_playbook_sections(path: Path):
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines and lines[0].startswith("# "), f"{path.name} must start with a '# <title>' line"
    headers = [ln.strip() for ln in lines if ln.startswith("## ")]
    assert headers == REQUIRED_SECTIONS, f"{path.name} sections {headers} != {REQUIRED_SECTIONS}"
    # Workflow must be a numbered list
    wf = text.split("## Workflow", 1)[1].split("## Codes and clauses", 1)[0]
    assert re.search(r"^\s*1\.\s", wf, re.M), f"{path.name}: Workflow must be numbered"


DISCIPLINES = {"structural", "civil", "electrical", "mechanical", "general"}
DELIVERABLES = {"calc-package", "memo", "register", "spec", "ifc", "mesh", "dxf-revision", "xlsx", "mop"}
MODALITIES = {"pdf-drawings", "pdf-specs", "xlsx", "dxf", "ifc", "png-sheets", "mixed"}


def test_index_rows_have_taxonomy_columns():
    from toolkit.playbooks import index

    rows = index.rows()
    assert {r["name"] for r in rows} == EXPECTED_NAMES
    assert len(rows) == len(EXPECTED_NAMES)
    for r in rows:
        assert set(r) == {"name", "discipline", "deliverable type", "input modality", "when to load"}
        assert r["discipline"] in DISCIPLINES, r
        for col, vocab in (("deliverable type", DELIVERABLES), ("input modality", MODALITIES)):
            items = [x.strip() for x in r[col].split(",")]
            assert items and set(items) <= vocab, (r["name"], col, items)
        assert len(r["when to load"]) > 20
    header = next(ln for ln in INDEX.read_text(encoding="utf-8").splitlines() if ln.startswith("|"))
    assert [c.strip() for c in header.strip("|").split("|")] == [
        "name", "discipline", "deliverable type", "input modality", "when to load"]


def test_index_filter():
    from toolkit.playbooks import index

    assert len(index.filter()) == len(EXPECTED_NAMES)
    ifc = {r["name"] for r in index.filter(kind="ifc")}
    assert {"mep-routing-ifc", "site-model-ifc"} <= ifc and "lv-cable-sizing" not in ifc
    elec = {r["name"] for r in index.filter(discipline="electrical")}
    assert "lv-cable-sizing" in elec and "lateral-load-path" not in elec
    assert {"constraint-register", "memo-writing"} <= elec  # general playbooks always apply
    both = {r["name"] for r in index.filter(kind="register", discipline="electrical")}
    assert "constraint-register" in both and "lv-cable-sizing" not in both
