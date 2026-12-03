"""Generate toolkit/data/clauses.json from engcalc docstrings and playbook `Codes and clauses` sections.

Usage: python tools/build_clause_index.py [--check]
Dev-side only. Deterministic: rows are sorted by clause id; `--check` exits 1 if the committed file is stale.
"""

from __future__ import annotations

import ast
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from toolkit.engcalc import clauses  # noqa: E402

ENGCALC = ROOT / "toolkit" / "engcalc"
PLAYBOOKS = ROOT / "toolkit" / "playbooks"
OUT = ROOT / "toolkit" / "data" / "clauses.json"


def _first_line(doc: str) -> str:
    return (doc.strip().splitlines() or [""])[0].strip().rstrip(".")[:140]


def build() -> list[dict]:
    """Rows `{clause_id, standard, topic, functions, playbooks}` sorted by clause id."""
    rows: dict[str, dict] = {}

    def row(cid: str, std: str) -> dict:
        return rows.setdefault(cid, {"clause_id": cid, "standard": std, "functions": [], "playbooks": [],
                                     "_fn_topic": "", "_hint": ""})

    for path in sorted(ENGCALC.glob("*.py")):
        if path.name in ("__init__.py", "clauses.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
                continue
            doc = ast.get_docstring(node) or ""
            for cid, std, hint in clauses.extract(doc):
                r = row(cid, std)
                name = f"{path.stem}.{node.name}"
                if name not in r["functions"]:
                    r["functions"].append(name)
                r["_fn_topic"] = r["_fn_topic"] or _first_line(doc)
                r["_hint"] = r["_hint"] or hint
    for path in sorted(PLAYBOOKS.glob("*.md")):
        if path.name == "INDEX.md":
            continue
        text = path.read_text(encoding="utf-8")
        title = text.splitlines()[0].lstrip("# ").strip() if text else path.stem
        for cid, std, hint in clauses.extract(clauses.codes_section(text)):
            r = row(cid, std)
            if path.stem not in r["playbooks"]:
                r["playbooks"].append(path.stem)
            if hint.lower().startswith("e.g"):
                hint = ""  # citation-format examples carry no topic
            r["_hint"] = r["_hint"] or hint or title
    out = []
    for cid in sorted(rows):
        r = rows[cid]
        topic = r["_fn_topic"]
        if r["_hint"] and r["_hint"].lower() not in topic.lower():
            topic = f"{topic} / {r['_hint']}" if topic else r["_hint"]
        out.append({"clause_id": cid, "standard": r["standard"], "topic": topic,
                    "functions": sorted(r["functions"]), "playbooks": sorted(r["playbooks"])})
    return out


def main(argv: list[str]) -> int:
    text = json.dumps(build(), indent=1, ensure_ascii=False) + "\n"
    if "--check" in argv:
        ok = OUT.exists() and OUT.read_text(encoding="utf-8") == text
        print("clauses.json up to date" if ok else "clauses.json is stale: run tools/build_clause_index.py")
        return 0 if ok else 1
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
