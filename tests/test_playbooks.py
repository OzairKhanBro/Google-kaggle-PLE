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
    "drawing-revision-package", "constraint-register", "memo-writing",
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
