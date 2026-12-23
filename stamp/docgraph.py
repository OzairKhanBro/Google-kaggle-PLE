"""Deterministic document graph over the workspace mirror (spec 3.3 "Document graph (rev)").

`build(root, workdir, out_dir=None, timeout_sec=240)` walks the mirror once
(no LLM) and returns a `DocGraph`:

- nodes: `file`, `page` (pdf page / dxf model space), `sheet` (xlsx worksheet
  or a drawing-sheet hub such as `S-201`), `table`, `callout` (a reference
  token with a bbox on a page), `spec-section` (code clause / CSI section /
  document heading), plus `tag`, `grid` and `storey` hubs;
- edges: `contains` (file -> unit, unit -> callout) and the cross-reference
  kinds from `toolkit.engcalc.docgraph_extract.extract_refs`: `sheet`,
  `detail`, `clause`, `csi`, `grid`, `tag` (callout/unit -> hub).

`index_markdown(max_chars)` is the briefing section; `find(query, k)` ranks
nodes by token overlap with an exact-match boost for sheet/clause/tag/grid
keys named in the query (no embeddings) and returns `Hit`s whose `bbox` can
be passed straight to `view_image(zoom_box=...)`. `neighbors(id, depth, ...)`
walks the edges both ways (breadth-first, at most `MAX_DEPTH` hops) so one
call answers "what cites NEC 310.16" or "what does sheet E-201 reference";
a hub resolved to a page (sheet S-201 -> plans.pdf p2) is also joined to that
page by a virtual `located-at` edge, which is what makes the second hop work.
`cite(id)` is the node as a ledger `source{file,page,clause}`, so a constraint
row can point at the exact document node it came from. The graph is persisted to
`<out_dir>/docgraph.json`. The build is time-boxed per file (files are
skipped once the budget is spent: `partial=True`) and skips files over
`MAX_FILE_BYTES`; a broken file is recorded in `errors` and never raises.
"""

from __future__ import annotations

import dataclasses
import json
import os
import posixpath
import re
import time
from typing import Any

from toolkit.engcalc import docgraph_extract as dx

MAX_FILE_BYTES = 50 * 2**20
MAX_CALLOUTS_PER_UNIT = 150
MAX_NODES = 60_000
MAX_DEPTH = 3
MAX_NEIGHBORS = 40
SNIPPET = 160
INDEX_CHARS = 4000
HUB_KIND = {"sheet": "sheet", "detail": "sheet", "clause": "spec-section", "csi": "spec-section",
            "grid": "grid", "tag": "tag"}
UNIT_KIND = {"page": "page", "sheet": "sheet", "table": "table", "storey": "storey", "section": "spec-section",
             "text": "page"}
_TOKEN = re.compile(r"[a-z0-9]+(?:[.\-/][a-z0-9]+)*")
_STOP = frozenset("the a an of to and or in on for see per at by with is are be as from this that".split())


@dataclasses.dataclass
class Node:
  id: str
  kind: str
  title: str = ""
  file: str = ""  # mirror-relative path ("" for unresolved hubs)
  page: int | None = None
  bbox: tuple[float, float, float, float] | None = None
  snippet: str = ""
  tokens: frozenset = dataclasses.field(default_factory=frozenset, repr=False, compare=False)


@dataclasses.dataclass(frozen=True)
class Edge:
  src: str
  dst: str
  kind: str
  text: str = ""


@dataclasses.dataclass(frozen=True)
class Hit:
  """One `find` result; `file` is the task-container path, `bbox` page fractions."""

  file: str
  page: int | None
  bbox: tuple[float, float, float, float] | None
  snippet: str
  score: float
  node_id: str = ""
  kind: str = ""


@dataclasses.dataclass(frozen=True)
class Step:
  """One `neighbors` result: `node` reached at `hop` from `via` over an edge of `kind`.

  `out` is True when the edge points away from `via` (via -> node), False when it points at it.
  """

  hop: int
  node: Node
  kind: str
  out: bool
  via: str
  text: str = ""


def tokens(text: str) -> frozenset:
  return frozenset(t for t in _TOKEN.findall(text.lower()) if t not in _STOP and len(t) > 1)


class DocGraph:
  """Nodes, edges and the two consumers: the briefing index and `find`."""

  def __init__(self, workdir: str = "/", root: str = ""):
    self.workdir, self.root = workdir, root
    self.nodes: dict[str, Node] = {}
    self.edges: list[Edge] = []
    self.partial = False
    self.skipped: list[str] = []
    self.errors: list[str] = []
    self.built_sec = 0.0
    self._links: dict[str, set[str]] = {}  # node id -> hub ids it references
    self._hub_members: dict[str, set[str]] = {}
    self._adj: dict[str, list[tuple[str, str, bool, str]]] | None = None  # built lazily by `neighbors`

  # --- construction ---------------------------------------------------------------

  def add(self, node: Node) -> Node:
    cur = self.nodes.get(node.id)
    if cur is None:
      if not node.tokens:
        node.tokens = tokens(f"{node.title} {node.snippet} {node.file}")
      self.nodes[node.id] = node
      return node
    if not cur.file and node.file:  # resolve a hub (e.g. sheet S-201 -> its page)
      cur.file, cur.page, cur.bbox = node.file, node.page, node.bbox
      cur.tokens = cur.tokens | tokens(node.file)
    if not cur.title and node.title:
      cur.title = node.title
    return cur

  def link(self, src: str, dst: str, kind: str, text: str = "") -> None:
    self.edges.append(Edge(src, dst, kind, text))
    self._adj = None
    if kind != "contains":
      self._links.setdefault(src, set()).add(dst)
      self._hub_members.setdefault(dst, set()).add(src)

  def hub(self, ref: dx.Ref) -> Node:
    title = ref.key.split(":", 1)[1]
    return self.add(Node(ref.key, HUB_KIND[ref.kind], title, tokens=tokens(title) | {title.lower()}))

  # --- queries ------------------------------------------------------------------------

  def full_path(self, rel: str) -> str:
    return posixpath.join(self.workdir, rel) if rel else ""

  def find(self, query: str, k: int = 10) -> list[Hit]:
    """Top-`k` located nodes for `query`: token overlap + exact sheet/clause/tag/grid boosts."""
    q = tokens(query)
    keys = {r.key for r in dx.extract_refs(query)} | {r.key for r in dx.extract_refs(query.upper())}
    low = query.strip().lower()
    scored: list[tuple[float, Node]] = []
    for node in self.nodes.values():
      if not node.file:
        continue
      score = len(q & node.tokens) / max(len(q), 1) if q else 0.0
      hubs = self._links.get(node.id, set())
      score += 2.0 * len(keys & hubs)
      if node.id in keys:
        score += 2.0  # the sheet/clause itself; located callouts win ties via overlap
      if low and len(low) >= 3 and (low in node.title.lower() or low in node.snippet.lower()):
        score += 1.0
      if score > 0:
        if node.kind == "callout":
          score += 0.25  # located precisely; preferred over the page it sits on at equal overlap
        scored.append((score, node))
    scored.sort(key=lambda sn: (-sn[0], sn[1].file, sn[1].page or 0, sn[1].id))
    return [Hit(self.full_path(n.file), n.page, n.bbox, n.snippet or n.title, round(s, 3), n.id, n.kind)
            for s, n in scored[:k]]

  def resolve(self, ref: str) -> str | None:
    """Node id for `ref`: an exact id, a reference token ("S-201", "NEC 310.16", "AHU-1"), else the top `find` hit."""
    ref = str(ref or "").strip()
    if not ref:
      return None
    if ref in self.nodes:
      return ref
    for r in [*dx.extract_refs(ref), *dx.extract_refs(ref.upper())]:
      if r.key in self.nodes:
        return r.key
    hits = self.find(ref, k=1)
    return hits[0].node_id if hits else None

  def neighbors(self, node_id: str, depth: int = 1, kinds: set[str] | None = None, direction: str = "both",
                limit: int = MAX_NEIGHBORS) -> list[Step]:
    """Nodes within `depth` hops of `node_id`, breadth-first, nearest first.

    Args:
      node_id: Start node (see `resolve`).
      depth: Hops to walk, clamped to 1..`MAX_DEPTH`.
      kinds: When given, only nodes of these kinds are returned (all kinds are still walked through).
      direction: "out" (what it references / contains), "in" (what references / contains it) or "both".
      limit: Most steps returned.
    """
    if node_id not in self.nodes:
      return []
    depth = max(1, min(int(depth or 1), MAX_DEPTH))
    adj = self._adjacency()
    seen, frontier, out = {node_id}, [node_id], []
    for hop in range(1, depth + 1):
      nxt = []
      for cur in frontier:
        for dst, kind, is_out, text in adj.get(cur, ()):
          if dst in seen or (direction == "out" and not is_out) or (direction == "in" and is_out):
            continue
          seen.add(dst)
          nxt.append(dst)
          node = self.nodes[dst]
          if kinds and node.kind not in kinds:
            continue
          out.append(Step(hop, node, kind, is_out, cur, text))
          if len(out) >= limit:
            return out
      frontier = nxt
    return out

  def cite(self, node_id: str) -> dict[str, str]:
    """The node as a ledger `source{file,page,clause}` (task-container path, page as text, clause title)."""
    n = self.nodes.get(node_id)
    if n is None:
      return {"file": "", "page": "", "clause": ""}
    clause = n.id.split(":", 1)[1] if n.kind == "spec-section" and n.id.startswith("spec:") else ""
    if not clause:  # a callout or page citing exactly one clause names it
      cited = [h for h in self._links.get(n.id, ()) if h.startswith("spec:")]
      clause = cited[0].split(":", 1)[1] if len(cited) == 1 else ""
    return {"file": self.full_path(n.file), "page": str(n.page) if n.page else "", "clause": clause}

  def _adjacency(self) -> dict[str, list[tuple[str, str, bool, str]]]:
    if self._adj is not None:
      return self._adj
    adj: dict[str, list[tuple[str, str, bool, str]]] = {}
    for e in self.edges:
      if e.src in self.nodes and e.dst in self.nodes:
        adj.setdefault(e.src, []).append((e.dst, e.kind, True, e.text))
        adj.setdefault(e.dst, []).append((e.src, e.kind, False, e.text))
    parent = {e.dst: e.src for e in self.edges if e.kind == "contains" and e.dst.startswith("callout:")}
    added: set[tuple[str, str]] = set()
    for e in self.edges:  # a page also points straight at what its callouts reference (one hop, not two)
      unit = parent.get(e.src)
      if e.kind != "contains" and unit in self.nodes and e.dst in self.nodes \
          and e.dst not in self._links.get(unit, ()) and (unit, e.dst) not in added:
        added.add((unit, e.dst))
        adj.setdefault(unit, []).append((e.dst, e.kind, True, e.text))
        adj.setdefault(e.dst, []).append((unit, e.kind, False, e.text))
    units: dict[tuple[str, int], list[str]] = {}
    for n in self.nodes.values():
      if "#" in n.id and n.kind != "callout" and n.file and n.page:
        units.setdefault((n.file, n.page), []).append(n.id)
    for n in self.nodes.values():  # resolved hub -> the page / sheet unit it lives on
      if "#" not in n.id and n.kind != "file" and n.file and n.page:
        for uid in units.get((n.file, n.page), ()):
          adj.setdefault(n.id, []).append((uid, "located-at", True, ""))
          adj.setdefault(uid, []).append((n.id, "located-at", False, ""))
    self._adj = adj
    return adj

  def index_markdown(self, max_chars: int = INDEX_CHARS) -> str:
    """Briefing section (<= `max_chars`): files, drawing sheets, spec sections, top tags."""
    files = [n for n in self.nodes.values() if n.kind == "file"]
    pages = sum(1 for n in self.nodes.values() if n.kind == "page")
    xrefs = sum(1 for e in self.edges if e.kind != "contains")
    head = (f"## Document graph: {len(files)} files, {pages} pages/sheets, {xrefs} cross-references"
            + (" (partial: time budget hit)" if self.partial else ""))
    tail = ("Use doc_find(query) for page + bbox, then view_image(path, page, zoom_box); "
            "doc_neighbors(node) follows references (what cites a clause, what a sheet points to).")
    sections: list[tuple[str, list[str]]] = [("Files:", [self._file_line(n) for n in sorted(files, key=lambda n: n.file)])]
    sheets = sorted((n for n in self.nodes.values() if n.kind == "sheet" and n.id.startswith("sheet:")),
                    key=lambda n: (-len(self._hub_members.get(n.id, ())), n.id))
    sections.append(("Drawing sheets (refs):", [
        f"- {n.title}: {n.file + (f' p{n.page}' if n.page else '') if n.file else 'not found in the set'} "
        f"({len(self._hub_members.get(n.id, ()))} refs)" for n in sheets]))
    specs = sorted((n for n in self.nodes.values() if n.kind == "spec-section"),
                   key=lambda n: (-len(self._hub_members.get(n.id, ())), n.id))
    sections.append(("Spec sections / clauses cited:", [
        f"- {n.title}" + (f" [{n.file}" + (f" p{n.page}" if n.page else "") + "]" if n.file else "")
        + f" ({len(self._hub_members.get(n.id, ()))})" for n in specs]))
    tags = sorted((n for n in self.nodes.values() if n.kind in ("tag", "grid")),
                  key=lambda n: (-len(self._hub_members.get(n.id, ())), n.id))
    sections.append(("Top tags / grids:", [
        ", ".join(f"{n.title} ({len(self._hub_members.get(n.id, ()))})" for n in tags[:40])] if tags else []))
    budget = max_chars - len(head) - len(tail) - 4
    body = _fit(sections, budget)
    return "\n".join(x for x in (head, body, tail) if x)[:max_chars]

  def _file_line(self, n: Node) -> str:
    units = [self.nodes[e.dst] for e in self.edges if e.src == n.id and e.kind == "contains" and e.dst in self.nodes]
    pages = sum(1 for u in units if u.kind == "page")
    bits = [f"{pages} pages" if pages > 1 else ""]
    sheets = [u.title for u in units if u.kind == "sheet"]
    if sheets:
      bits.append("sheets: " + ", ".join(sheets[:6]) + (" ..." if len(sheets) > 6 else ""))
    ids = sorted({u.id.split(":", 1)[1] for u in (self.nodes[h] for h in self._hubs_of(units)) if u.kind == "sheet" and u.file == n.file})
    if ids:
      bits.append("sheet ids: " + ", ".join(ids[:8]) + (" ..." if len(ids) > 8 else ""))
    desc = "; ".join(b for b in bits if b)
    title = n.title if n.title and n.title != posixpath.basename(n.file) else ""
    return f"- {n.file}" + (f" — {title}" if title else "") + (f" ({desc})" if desc else "")

  def _hubs_of(self, units: list[Node]) -> set[str]:
    out: set[str] = set()
    for u in units:
      out |= self._links.get(u.id, set())
      for e in self.edges:
        if e.src == u.id and e.kind == "contains":
          out |= self._links.get(e.dst, set())
    return out

  # --- persistence --------------------------------------------------------------------

  def to_dict(self) -> dict[str, Any]:
    return {
        "workdir": self.workdir, "root": self.root, "partial": self.partial, "built_sec": round(self.built_sec, 2),
        "skipped": self.skipped, "errors": self.errors,
        "nodes": [{k: v for k, v in dataclasses.asdict(n).items() if k != "tokens" and v not in ("", None)}
                  for n in self.nodes.values()],
        "edges": [dataclasses.asdict(e) for e in self.edges],
    }

  def save(self, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
      json.dump(self.to_dict(), fh, ensure_ascii=False)

  @classmethod
  def from_dict(cls, data: dict[str, Any]) -> "DocGraph":
    g = cls(str(data.get("workdir") or "/"), str(data.get("root") or ""))
    g.partial, g.built_sec = bool(data.get("partial")), float(data.get("built_sec") or 0)
    g.skipped, g.errors = list(data.get("skipped") or []), list(data.get("errors") or [])
    for n in data.get("nodes") or []:
      bbox = tuple(n["bbox"]) if n.get("bbox") else None
      g.add(Node(n["id"], n["kind"], n.get("title", ""), n.get("file", ""), n.get("page"), bbox, n.get("snippet", "")))
    for e in data.get("edges") or []:
      g.link(e["src"], e["dst"], e["kind"], e.get("text", ""))
    return g

  @classmethod
  def load(cls, path: str) -> "DocGraph":
    with open(path, encoding="utf-8") as fh:
      return cls.from_dict(json.load(fh))


def _fit(sections: list[tuple[str, list[str]]], budget: int) -> str:
  """Lays sections out within `budget` chars, sharing space evenly and truncating long lists."""
  out: list[str] = []
  live = [(h, lines) for h, lines in sections if lines]
  for i, (heading, lines) in enumerate(live):
    share = budget // max(len(live) - i, 1)
    block, used = [heading], len(heading) + 1
    for n, line in enumerate(lines):
      if used + len(line) + 1 > share - 12:
        block.append(f"  ... +{len(lines) - n} more")
        break
      block.append(line)
      used += len(line) + 1
    text = "\n".join(block)
    budget -= len(text) + 1
    out.append(text)
  return "\n".join(out)


# --- build ----------------------------------------------------------------------------


def _files(root: str) -> list[tuple[str, int]]:
  out = []
  for dirpath, dirnames, filenames in os.walk(root):
    dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in ("__pycache__", "node_modules"))
    for name in sorted(filenames):
      if name.startswith("."):
        continue
      full = os.path.join(dirpath, name)
      try:
        out.append((os.path.relpath(full, root).replace(os.sep, "/"), os.path.getsize(full)))
      except OSError:
        continue
  return out


def _snippet(text: str, start: int, end: int) -> str:
  s, e = max(0, start - SNIPPET // 2), min(len(text), end + SNIPPET // 2)
  return " ".join(text[s:e].split())


def _add_unit(g: DocGraph, rel: str, i: int, unit: dx.Unit) -> None:
  kind = UNIT_KIND.get(unit.kind, "page")
  uid = f"{kind}:{rel}#{unit.page if unit.page else i}"
  refs = dx.extract_refs(unit.text)
  node = g.add(Node(uid, kind, unit.title, rel, unit.page, None, " ".join(unit.text[:SNIPPET].split()),
                    tokens=tokens(unit.text[:50_000]) | tokens(unit.title) | tokens(rel)))
  g.link(f"file:{rel}", uid, "contains")
  if unit.sheet_id:
    g.add(Node(f"sheet:{unit.sheet_id}", "sheet", unit.sheet_id, rel, unit.page))
  if kind == "spec-section":
    for r in refs:
      if r.kind in ("clause", "csi") and r.start < len(unit.title) + 2:
        g.add(Node(r.key, "spec-section", unit.title, rel, unit.page))  # heading names the clause itself
  seen: set[str] = set()
  n_callouts = 0
  for r in refs:
    hub = g.hub(r)
    bbox = dx.bbox_for(unit, r.start, r.end)
    if bbox is not None and n_callouts < MAX_CALLOUTS_PER_UNIT and (r.key, bbox) not in seen:
      n_callouts += 1
      seen.add((r.key, bbox))
      cid = f"callout:{rel}#{unit.page or i}:{n_callouts}"
      g.add(Node(cid, "callout", r.label, rel, unit.page, bbox, _snippet(unit.text, r.start, r.end)))
      g.link(uid, cid, "contains")
      g.link(cid, hub.id, r.kind, r.label)
    elif r.key not in seen:
      seen.add(r.key)
      g.link(uid, hub.id, r.kind, r.label)


def build(root: str, workdir: str = "/", out_dir: str | None = None, timeout_sec: float = 240.0,
          files: list[tuple[str, int]] | None = None) -> DocGraph:
  """Builds the graph over the mirror at `root` (see module docstring).

  Args:
    root: Mirror directory (harness-side).
    workdir: Task-container directory the mirror maps to (for `Hit.file`).
    out_dir: When given, writes `<out_dir>/docgraph.json`.
    timeout_sec: Wall-clock budget; remaining files are skipped once spent.
    files: `(rel, bytes)` list to index instead of walking `root`.
  """
  t0 = time.monotonic()
  g = DocGraph(workdir, root)
  for rel, size in (files if files is not None else _files(root)):
    if time.monotonic() - t0 > timeout_sec or len(g.nodes) >= MAX_NODES:
      g.partial = True
      break
    if size > MAX_FILE_BYTES:
      g.skipped.append(f"{rel} ({size / 2**20:.0f} MB > {MAX_FILE_BYTES // 2**20} MB)")
      continue
    g.add(Node(f"file:{rel}", "file", posixpath.basename(rel), rel, snippet=f"{size} bytes"))
    try:
      units = dx.extract(os.path.join(root, rel))
    except Exception as exc:  # pylint: disable=broad-except
      g.errors.append(f"{rel}: {type(exc).__name__}: {str(exc)[:120]}")
      continue
    for i, unit in enumerate(units, start=1):
      _add_unit(g, rel, i, unit)
  g.built_sec = time.monotonic() - t0
  if out_dir:
    g.save(os.path.join(out_dir, "docgraph.json"))
  return g


def format_hits(hits: list[Hit]) -> str:
  """`doc_find` output: one block per hit with a ready-to-call `view_image` line when there is a bbox."""
  if not hits:
    return "no hits"
  lines = []
  for n, h in enumerate(hits, start=1):
    where = h.file + (f" page {h.page}" if h.page else "")
    lines.append(f"{n}. [{h.kind}] {where} (score {h.score:g})" + (f" bbox {list(h.bbox)}" if h.bbox else "")
                 + (f" id={h.node_id!r}" if h.node_id else ""))
    lines.append(f"   {h.snippet[:SNIPPET]}")
    if h.bbox and h.file.lower().endswith(".pdf"):
      lines.append(f"   view_image(path={h.file!r}, page={h.page}, zoom_box={zoom_box(h.bbox)})")
  return "\n".join(lines)


def format_neighbors(g: DocGraph, start: str, steps: list[Step]) -> str:
  """`doc_neighbors` output: the start node with its ledger source, then one line per step."""
  n = g.nodes[start]
  where = g.full_path(n.file) + (f" page {n.page}" if n.page else "") if n.file else "not located in the input set"
  lines = [f"[{n.kind}] {n.id!r} {n.title or ''} | {where}".rstrip(),
           f"ledger source: {json.dumps(g.cite(start), ensure_ascii=False)}"]
  if not steps:
    lines.append("no neighbors")
    return "\n".join(lines)
  for s in steps:
    m = s.node
    arrow = f"-{s.kind}->" if s.out else f"<-{s.kind}-"
    loc = (g.full_path(m.file) + (f" p{m.page}" if m.page else "")) if m.file else "unlocated"
    text = m.snippet or m.title
    lines.append(f"{s.hop}. {arrow} [{m.kind}] {m.id!r} | {loc}" + (f" | {text[:120]}" if text else ""))
    if m.bbox and m.file.lower().endswith(".pdf"):
      lines.append(f"   view_image(path={g.full_path(m.file)!r}, page={m.page}, zoom_box={zoom_box(m.bbox)})")
  return "\n".join(lines)


def zoom_box(bbox: tuple[float, float, float, float], pad: float = 0.08) -> list[float]:
  """`bbox` padded by `pad` of the page on each side and clamped to 0..1 (a readable crop)."""
  x0, y0, x1, y1 = bbox
  return [round(max(0.0, x0 - pad), 3), round(max(0.0, y0 - pad), 3),
          round(min(1.0, x1 + pad), 3), round(min(1.0, y1 + pad), 3)]
