"""Recon: what the task container offers, what the task asks for (spec 3.3.1, 3.5, 10).

`probe(session, task, llm=None, cfg=None)` runs a handful of `exec` commands
in the task container (python version, installed packages, file tree), parses
deliverable paths out of the instruction, indexes each MCP server's tools and
sends one tiny image through the model to learn whether the endpoint accepts
vision input (a 400 switches vision off for the run: `cfg.vision_ok`).

**[rev]** `probe(..., workspace=Workspace, ship=inject.ship)` also runs the
mirror, the toolkit injection and the vision probe concurrently
(`asyncio.gather` under a semaphore of `CONCURRENCY`), then builds the
document graph (`stamp.docgraph`) over the mirror when `cfg.docgraph` is on;
the briefing carries `workspace`, `site_dir` and `docgraph_index`.

**[plan 07 T1]** `required_ids(instruction, requirement_files(mirror))` fills
`briefing.required_ids`: IDs at list-item/table-row heads of the instruction and
in the first/id columns of requirement-like input files (`STAMP_REGISTER_IDS`).

`Briefing.markdown()` is the compact (<= ~3,000 chars) summary that the
planner, builder and verifier prompts embed, plus the <= 4,000-char document
graph index when one was built.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import posixpath
import re
import struct
import zlib
from typing import Any

import openai

from stamp import paths, taskbridge

EXCLUDE_DIRS = ("tools", ".apps_data", "node_modules", "__pycache__", ".git")
DENY_NAMES = ("tests", "reference", ".plebench")  # exact segment names (paths.DENY_EXACT)
DENY_GLOBS = ("ground_truth*", "grader*")  # segment prefixes (paths.DENY_PREFIXES)
ALWAYS_EXT = (".zip", ".xlsx", ".docx", ".md", ".py", ".ifc", ".csv", ".json", ".pdf", ".dxf")
KEYWORDS = re.compile(r"\b(deliverables?|save|write|written|create|submit|submission|outputs?|produce|export)\b", re.I)
MAX_TREE = 20000
MAX_MCP_TOOLS = 40
MARKDOWN_CHARS = 3000
CONCURRENCY = 6  # [rev] in-flight protocol limit is 8; recon branches share this semaphore
DOCGRAPH_INDEX_CHARS = 4000
REQUIRED_MD_CHARS = 400
# packages worth naming in the briefing; everything else is counted
RELEVANT = frozenset(
    "numpy scipy pandas shapely openpyxl xlsxwriter ezdxf ifcopenshell pypdf pdfplumber pymupdf "
    "python-docx docx lxml pillow networkx matplotlib trimesh reportlab fluids coolprop psychrolib "
    "sympy pint pynitefea sectionproperties ht numpy-financial pypdfium2 rapidocr-onnxruntime "
    "opencv-python requests pyyaml xlrd tabulate".split()
)

_ABS_PATH = re.compile(r"(?<![\w.])(?:/[\w.\-+@]+)+")
_REL_PATH = re.compile(r"(?<![\w/.\-])(?:output|outputs|deliverables?|results?|out)/[\w.\-+/]*")
_BARE_FILE = re.compile(r"(?<![\w/.\-])[\w\-]+\.(?:zip|xlsx|docx|md|py|ifc|csv|json|pdf|dxf|txt|xml|yaml|yml)\b")
_UNDER_DIR = re.compile(r"\b(?:under|in|into|to|inside)\s+[`'\"]?((?:[\w.\-]+/)+)")
_SENTENCE = re.compile(r"(?<=[.!?\n])\s+|\n")
_TRAIL = ".,;:)]}'\"`"


@dataclasses.dataclass
class Briefing:
  """What recon learned about the task container and the task."""

  python: str  # "3.11.4" or "" when python3 is missing
  packages: dict[str, str]
  has_pip: bool
  tree: list[tuple[str, int, str]]  # (absolute path, bytes, kind = extension without the dot)
  deliverables: list[str]
  mcp_index: dict[str, list[tuple[str, str]]] | None
  total_mb: float
  vision_ok: bool
  kind: str = "blind"  # TaskKind: blind | world | geometry (see `classify_kind`)
  discipline_hint: str = ""  # structural | civil | electrical | mechanical | "" (see `discipline_hint`)
  # [rev] filled by probe(..., workspace=, ship=): the mirrored Workspace (or None), the injected
  # toolkit site dir ("" when none) and the document graph index for the prompts ("" when off/failed)
  workspace: Any = None
  site_dir: str = ""
  required_files: list[str] = dataclasses.field(default_factory=list)  # names a zip deliverable must hold
  docgraph_index: str = ""
  sources_md: str = ""  # complete text of the main project documents (`stamp.sources.pack`)
  sources: list[str] = dataclasses.field(default_factory=list)  # their task-container paths
  arch: str = ""  # [rev2] `uname -m` normalised (x86_64 | aarch64); picks the injected native binaries
  # [plan 07 T1] IDs the task enumerates (instruction lists/tables, requirement-like input files);
  # `verify.acceptance` checks register deliverables against them
  required_ids: list[str] = dataclasses.field(default_factory=list)

  @property
  def python_tag(self) -> str:
    """CPython ABI tag such as `cp311`, or "" when unknown."""
    m = re.match(r"(\d+)\.(\d+)", self.python or "")
    return f"cp{m.group(1)}{m.group(2)}" if m else ""

  def markdown(self) -> str:
    """Compact briefing for prompts (about `MARKDOWN_CHARS` at most)."""
    parts = [self._deliverables_md(), self._python_md(), self._mcp_md()]
    budget = MARKDOWN_CHARS - sum(len(p) + 2 for p in parts)
    text = "\n\n".join([self._tree_md(max(400, budget))] + [p for p in parts if p])
    if self.docgraph_index:
      text += "\n\n" + self.docgraph_index[:DOCGRAPH_INDEX_CHARS]
    if self.sources_md:
      text += "\n\n" + self.sources_md
    return text

  def _deliverables_md(self) -> str:
    head = f"## Task kind: {self.kind}" + (f"; discipline hint: {self.discipline_hint}" if self.discipline_hint else "")
    head += self._required_md()
    if not self.deliverables:
      return head + "\n## Deliverables\n(none parsed from the instruction; derive them from the task text)"
    return head + "\n## Deliverables (paths verbatim from the instruction)\n" + "\n".join(
        f"- {p}" for p in self.deliverables)

  def _required_md(self) -> str:
    if not self.required_ids:
      return ""
    listed = ", ".join(self.required_ids)
    if len(listed) > REQUIRED_MD_CHARS:
      listed = listed[:REQUIRED_MD_CHARS].rsplit(", ", 1)[0] + " ..."
    return (f"\n## Enumerated IDs ({len(self.required_ids)}; a register that lists IDs of one of these families "
            f"must carry every ID of that family)\n{listed}")

  def _python_md(self) -> str:
    if not self.python:
      return "## Task container Python\npython3 not found"
    named = sorted((n, v) for n, v in self.packages.items() if n.lower() in RELEVANT)
    rest = len(self.packages) - len(named)
    line = ", ".join(f"{n} {v}" for n, v in named) or "none of the usual engineering packages"
    if rest > 0:
      line += f" (+{rest} other{'s' if rest != 1 else ''})"
    pip = "pip available" if self.has_pip else "no pip (no network anyway)"
    return f"## Task container Python\nPython {self.python} ({pip}); {len(self.packages)} packages: {line}"

  def _mcp_md(self) -> str:
    if not self.mcp_index:
      return ""
    lines = ["## MCP servers (use mcp_find / mcp_call)"]
    for server, tools in self.mcp_index.items():
      names = ", ".join(n for n, _ in tools[:12]) + (" ..." if len(tools) > 12 else "")
      lines.append(f"- {server}: {len(tools)} tools: {names}")
    return "\n".join(lines)

  def _tree_md(self, budget: int) -> str:
    if not self.tree:
      return "## Input tree\n(no files under workdir)"
    by_kind: dict[str, list[tuple[str, int]]] = {}
    for path, size, kind in self.tree:
      by_kind.setdefault(kind or "(none)", []).append((path, size))
    head = f"## Input tree: {len(self.tree)} files, {self.total_mb:.1f} MB"
    groups = sorted(by_kind.items(), key=lambda kv: -sum(s for _, s in kv[1]))
    lines = [head, "By type: " + "; ".join(
        f"{k} x{len(v)} ({sum(s for _, s in v) / 2**20:.1f} MB)" for k, v in groups[:14]
    ) + (f"; +{len(groups) - 14} more types" if len(groups) > 14 else "")]
    largest = sorted(self.tree, key=lambda t: -t[1])[:10]
    lines.append("Largest: " + "; ".join(f"{p} ({_human(s)})" for p, s, _ in largest))
    listing = sorted(p for p, _, _ in self.tree)
    text = "\n".join(lines) + "\nFiles:\n" + "\n".join(listing)
    if len(text) <= budget:
      return text
    text = "\n".join(lines)
    if len(text) > budget:
      text = text[: budget - 4] + " ..."
    return text


def _human(size: int) -> str:
  return f"{size / 2**20:.1f} MB" if size >= 2**20 else f"{size / 1024:.0f} KB" if size >= 1024 else f"{size} B"


# --- deliverables -------------------------------------------------------------


def required_files(instruction: str, tree: Any = ()) -> list[str]:
  """File names the instruction mentions that are not among the inputs, so they are for the agent to write.

  A name that exists only below a template folder counts too. Used for the contents of a zip deliverable.
  """
  inputs = {posixpath.basename(p).lower() for p in tree if "template" not in posixpath.dirname(p).lower()}
  out: list[str] = []
  for m in _BARE_FILE.finditer(instruction or ""):
    name = m.group(0)
    if name.lower().endswith(".zip") or name.lower() in inputs or name in out:
      continue
    out.append(name)
  return out


def deliverables(instruction: str, existing: Any = (), workdir: str = "") -> list[str]:
  """Deliverable paths named by `instruction`, verbatim, in order, deduplicated.

  Rules: every absolute path and every `output/...` path with an extension in
  `ALWAYS_EXT` is a deliverable; other path-like tokens count only when their
  sentence mentions saving, writing, submitting or a deliverable; bare file
  names are joined to a directory named with "under/in/to <dir>/" in the same
  sentence. A path already present in `existing` (the input tree) is an input,
  not a deliverable, unless its sentence carries one of those keywords. Paths
  on the fair-play deny-list are never listed.
  """
  found: list[str] = []
  existing = set(existing)
  # inputs addressed by bare name live in the workdir or in a task directory the
  # instruction names absolutely ("documents are under `/filesystem/x/`")
  input_dirs = {workdir.rstrip("/")} if workdir else set()
  input_dirs |= {m.group(0).rstrip(_TRAIL).rstrip("/") for m in _ABS_PATH.finditer(instruction or "")
                 if not posixpath.splitext(m.group(0).rstrip(_TRAIL))[1]}
  existing_names = {posixpath.basename(path) for path in existing
                    if not workdir or posixpath.dirname(path) in input_dirs}
  for sentence in _SENTENCE.split(instruction or ""):
    keyed = bool(KEYWORDS.search(sentence))
    target = _UNDER_DIR.search(sentence)
    seen_in_sentence: set[str] = set()
    for m in list(_ABS_PATH.finditer(sentence)) + list(_REL_PATH.finditer(sentence)):
      tok = m.group(0).rstrip(_TRAIL)
      if not tok or tok.endswith("/") or paths.deny(tok) or (tok in existing and not keyed):
        continue
      ext = posixpath.splitext(tok)[1].lower()
      relative_out = not tok.startswith("/")
      if ext in ALWAYS_EXT or relative_out or (keyed and ext):
        if ext:
          found.append(tok)
          seen_in_sentence.add(posixpath.basename(tok))
    if not keyed:
      continue
    if target and re.fullmatch(r"(?:output|outputs|deliverables?|results?|out)/", target[1], re.I):
      trailing = sentence[target.end():].lstrip("`'\"").strip()
      if not _BARE_FILE.match(trailing) or sentence[target.end():].startswith(("`", "'", '"')):
        found.append(target[1])
    for m in _BARE_FILE.finditer(sentence):
      name = m.group(0)
      if name in seen_in_sentence or any(f.endswith("/" + name) for f in found):
        continue
      tok = (target.group(1) + name) if target else name
      if not target and name in existing_names and not re.search(r"\b(update|overwrite|in place)\b", sentence, re.I):
        continue
      if not paths.deny(tok):
        found.append(tok)
  absolute = [path for path in found if path.startswith("/")]
  unique = {}
  for path in found:
    if not path.startswith("/") and any(a.endswith("/" + path.lstrip("./")) for a in absolute):
      continue  # relative alias of an absolute deliverable ("output/submission.zip")
    key = posixpath.normpath(posixpath.join(workdir, path)) if workdir else path
    unique.setdefault(key, path)
  return [path for key, path in unique.items()
          if not path.endswith("/") or not any(other != key and other.startswith(key.rstrip("/") + "/")
                                                for other in unique)]


# --- task kind and discipline (plan A6 [rev]) ------------------------------------

TaskKind = str  # "blind" | "world" | "geometry"
WORLD_ROOTS = ("/filesystem/", "/app/output/", ".apps_data")
_GEOMETRY_WORDS = re.compile(r"\b(ifc|routing|route[sd]?|clash(?:es|ing)?)\b", re.I)
_ROOT_MENTION = re.compile(r"(?<![\w.])(?:/filesystem/|/app/output/|\.apps_data)(?![\w.\-])")
DISCIPLINE_WORDS: dict[str, tuple[str, ...]] = {
    "structural": ("beam", "column", "footing", "moment", "shear", "deflection", "rebar", "steel", "concrete",
                   "seismic", "truss", "girder", "slab", "load", "bearing", "anchor", "weld", "bolt"),
    "civil": ("grading", "stormwater", "culvert", "pavement", "earthwork", "drainage", "retaining", "soil",
              "geotech", "survey", "site", "runoff", "catchment", "embankment", "slope"),
    "electrical": ("conduit", "breaker", "panel", "voltage", "ampacity", "nec", "feeder", "transformer",
                   "circuit", "lighting", "kva", "wire", "cable", "switchgear", "grounding", "photovoltaic"),
    "mechanical": ("hvac", "duct", "pump", "chiller", "boiler", "airflow", "cfm", "psychrometric",
                   "refrigerant", "ashrae", "piping", "valve", "head loss", "cooling", "heating", "ventilation"),
}


def _is_root(path: str) -> bool:
  tok = path.strip()
  return bool(tok) and (tok.endswith("/") or not posixpath.splitext(tok)[1] or ".apps_data" in tok.split("/"))


def classify_kind(instruction: str, deliverables: list[str], mcp_servers: Any) -> TaskKind:
  """`world` (MCP servers or a directory-root deliverable), `geometry` (an `.ifc`
  deliverable, or `solution.py` with IFC/routing/clash in the instruction), else `blind`."""
  if mcp_servers or any(_is_root(p) for p in deliverables) or _ROOT_MENTION.search(instruction or ""):
    return "world"
  for p in deliverables:
    base = posixpath.basename(p.rstrip("/")).lower()
    if base.endswith(".ifc") or (base == "solution.py" and _GEOMETRY_WORDS.search(instruction or "")):
      return "geometry"
  return "blind"


def discipline_hint(instruction: str) -> str:
  """The discipline whose keywords occur most in `instruction`; "" when none occur."""
  text = (instruction or "").lower()
  counts = {d: sum(len(re.findall(r"\b" + re.escape(w) + r"s?\b", text)) for w in words)
            for d, words in DISCIPLINE_WORDS.items()}
  best = max(counts, key=lambda d: (counts[d], -list(DISCIPLINE_WORDS).index(d)))
  return best if counts[best] > 0 else ""


# --- probes -------------------------------------------------------------------


def _exclude_find(workdir: str) -> str:
  names = [*EXCLUDE_DIRS, *DENY_NAMES]
  prune = " -o ".join([f"-name {taskbridge_sq(n)}" for n in names] + [f"-name {taskbridge_sq(g)}" for g in DENY_GLOBS])
  return f"find {taskbridge_sq(workdir)} \\( {prune} \\) -prune -o -type f"


def taskbridge_sq(text: str) -> str:
  return "'" + str(text).replace("'", "'\\''") + "'"


async def _run(session: Any, command: str, timeout: int = 120) -> tuple[int, str]:
  try:
    r = await session.exec(command, timeout_sec=timeout)
  except taskbridge.Cancelled:
    raise
  except Exception as exc:  # pylint: disable=broad-except
    return 1, f"{type(exc).__name__}: {exc}"
  return int(r.get("exit_code") or 0), str(r.get("output") or "")


async def probe_python(session: Any) -> tuple[str, dict[str, str], bool]:
  """Returns (version, packages, has_pip) from the task container."""
  code, out = await _run(session, "python3 -c 'import sys;print(\"%d.%d.%d\"%sys.version_info[:3])'")
  version = out.strip().splitlines()[0].strip() if code == 0 and out.strip() else ""
  if not re.match(r"\d+\.\d+", version):
    return "", {}, False
  code, out = await _run(session, "python3 -m pip list --format=json --disable-pip-version-check 2>/dev/null")
  packages = _parse_pip(out) if code == 0 else None
  has_pip = packages is not None
  if packages is None:
    code, out = await _run(
        session,
        "python3 -c 'import json,importlib.metadata as m;"
        "print(json.dumps({d.metadata[\"Name\"]:d.version for d in m.distributions() if d.metadata[\"Name\"]}))'",
    )
    packages = _parse_json_dict(out) if code == 0 else {}
  return version, packages, has_pip


def _parse_pip(out: str) -> dict[str, str] | None:
  start = out.find("[")
  if start < 0:
    return None
  try:
    rows = json.loads(out[start:])
  except ValueError:
    return None
  if not isinstance(rows, list):
    return None
  return {str(r["name"]): str(r.get("version", "")) for r in rows if isinstance(r, dict) and r.get("name")}


def _parse_json_dict(out: str) -> dict[str, str]:
  start = out.find("{")
  try:
    data = json.loads(out[start:]) if start >= 0 else {}
  except ValueError:
    return {}
  return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


async def probe_arch(session: Any) -> str:
  """`uname -m` of the task container as a release-asset arch (`x86_64`, `aarch64`); "" when unknown."""
  code, out = await _run(session, "uname -m", timeout=30)
  arch = out.strip().splitlines()[0].strip().lower() if code == 0 and out.strip() else ""
  return {"arm64": "aarch64", "amd64": "x86_64"}.get(arch, arch)


async def probe_tree(session: Any, workdir: str) -> list[tuple[str, int, str]]:
  """(path, size, kind) for files under `workdir`, excluded dirs and denied paths dropped."""
  base = _exclude_find(workdir)
  code, out = await _run(session, base + " -printf '%s %p\\n' 2>/dev/null", timeout=300)
  if code != 0 or not out.strip():
    code, out = await _run(session, base + " -exec stat -c '%s %n' {} + 2>/dev/null", timeout=300)
  tree: list[tuple[str, int, str]] = []
  for line in out.splitlines():
    size, _, path = line.strip().partition(" ")
    if not size.isdigit() or not path or paths.deny(path):
      continue
    if any(seg in EXCLUDE_DIRS for seg in path.split("/")):
      continue
    ext = posixpath.splitext(path)[1].lower().lstrip(".")
    tree.append((path, int(size), ext))
    if len(tree) >= MAX_TREE:
      break
  return tree


async def probe_mcp(session: Any) -> dict[str, list[tuple[str, str]]] | None:
  """{server name: [(tool, one-line description)]} for every reachable MCP server."""
  servers = list(getattr(session, "mcp_servers", None) or [])
  if not servers:
    return None
  index: dict[str, list[tuple[str, str]]] = {}
  for server in servers:
    url = str(server.get("url") or "")
    name = str(server.get("name") or url)
    try:
      client = taskbridge.MCPClient(session, url)
      await client.initialize()
      tools = await client.list_tools()
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      await session.log(f"recon: MCP server {name}: {type(exc).__name__}: {exc}"[:500])
      continue
    index[name] = [
        (str(t.get("name")), str(t.get("description") or "").strip().splitlines()[0][:80]
         if str(t.get("description") or "").strip() else "")
        for t in tools[:MAX_MCP_TOOLS]
    ]
  return index or None


def tiny_png(side: int = 64) -> bytes:
  """A `side`x`side` mid-grey RGB PNG built from the stdlib (no Pillow)."""
  raw = b"".join(b"\x00" + bytes([128, 128, 128]) * side for _ in range(side))

  def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

  return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
          + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


async def probe_vision(llm: Any, session: Any, cfg: Any = None) -> bool:
  """One tiny image through the model: False when the endpoint answers 400."""
  mode = str(getattr(cfg, "vision", "auto") or "auto").lower()
  if mode in ("off", "0", "false", "no"):
    return False
  from stamp.config import vision_capability

  capability = vision_capability(getattr(cfg, "model_name", ""))
  if capability is not None:
    return capability
  if mode in ("on", "1", "true", "yes") or llm is None or getattr(cfg, "fake_llm", False):
    return True
  import base64  # pylint: disable=import-outside-toplevel

  uri = "data:image/png;base64," + base64.b64encode(tiny_png()).decode()
  messages = [
      {"role": "system", "content": "Reply with one word."},
      {"role": "user", "content": [
          {"type": "text", "text": "What colour is this square?"},
          {"type": "image_url", "image_url": {"url": uri}},
      ]},
  ]
  try:
    await llm.chat(messages, [], effort="low", max_output_tokens=1024, phase="recon-vision")
  except openai.APIStatusError as exc:
    if exc.status_code == 400:
      await session.log(f"recon: vision off for this run (400: {str(exc)[:200]})")
      return False
    await session.log(f"recon: vision probe inconclusive ({type(exc).__name__}); keeping images on")
  except taskbridge.Cancelled:
    raise
  except Exception as exc:  # pylint: disable=broad-except
    await session.log(f"recon: vision probe inconclusive ({type(exc).__name__}: {str(exc)[:200]}); keeping images on")
  return True


async def probe(session: Any, task: dict[str, Any], llm: Any = None, cfg: Any = None,
                workspace: Any = None, ship: Any = None) -> Briefing:
  """Collects the `Briefing` for `session` (see module docstring).

  Args:
    session: `taskbridge.Session` (or a fake) for the task container.
    task: The task message (unused beyond `session`; kept for the call shape).
    llm: `stamp.llm.LLM` for the vision probe; `None` skips it (vision on).
    cfg: `stamp.config.Config`; gets `vision_ok` (and `site_dir`) set when given.
    workspace: `Workspace` class (`(session, workdir, root)`); when given the
      tree is mirrored concurrently with the other probes (**[rev]**).
    ship: `inject.ship`-shaped coroutine function; when given the toolkit is
      shipped concurrently (**[rev]**).
  """
  del task  # everything needed is on the session
  workdir = str(getattr(session, "workdir", None) or "/")
  (python, packages, has_pip), tree, arch = await asyncio.gather(
      probe_python(session), probe_tree(session, workdir), probe_arch(session))
  total_mb = round(sum(s for _, s, _ in tree) / 2**20, 2)
  instruction = str(getattr(session, "instruction", "") or "")
  wanted = deliverables(instruction, (p for p, _, _ in tree), workdir)
  briefing = Briefing(python, packages, has_pip, tree, wanted, None, total_mb, True)
  briefing.kind = classify_kind(instruction, wanted, getattr(session, "mcp_servers", None))
  briefing.discipline_hint = discipline_hint(instruction)
  if any(p.lower().endswith(".zip") for p in wanted):
    briefing.required_files = required_files(instruction, [p for p, _, _ in tree])
  briefing.arch = arch  # inject picks binaries by arch
  sem = asyncio.Semaphore(CONCURRENCY)

  async def bounded(name: str, coro: Any, default: Any) -> Any:
    async with sem:
      try:
        return await coro
      except (taskbridge.Cancelled, asyncio.CancelledError):
        raise
      except Exception as exc:  # pylint: disable=broad-except
        await session.log(f"recon: {name} failed: {type(exc).__name__}: {str(exc)[:300]}")
        return default

  ws = workspace(session, workdir, getattr(cfg, "ws_root", None)) if workspace else None
  mirrored, site, briefing.mcp_index, briefing.vision_ok = await asyncio.gather(
      bounded("mirror", ws.mirror(int(getattr(cfg, "mirror_max_mb", 400) or 400)), False) if ws else _value(False),
      bounded("inject", ship(session, briefing, cfg=cfg), None) if ship else _value(None),
      bounded("mcp", probe_mcp(session), None),
      bounded("vision", probe_vision(None if getattr(cfg, "recon_only", False) else llm, session, cfg), True),
  )
  briefing.workspace = ws if (ws is not None and mirrored) else None
  briefing.site_dir = str(site or "")
  if cfg is not None:
    cfg.vision_ok = briefing.vision_ok
    if site:
      cfg.site_dir = str(site)
  await session.log(
      f"recon: python {python or 'none'} ({briefing.arch or 'arch?'}), {len(packages)} packages, pip={has_pip}, {len(tree)} files "
      f"({total_mb} MB), deliverables={wanted}, mcp={ {k: len(v) for k, v in (briefing.mcp_index or {}).items()} }, "
      f"vision={briefing.vision_ok}, kind={briefing.kind}, discipline={briefing.discipline_hint or '-'}, "
      f"mirrored={bool(briefing.workspace)}, site={briefing.site_dir or 'none'}, zip contents={briefing.required_files}"
  )
  if getattr(cfg, "register_ids", True):
    try:
      files = (await asyncio.to_thread(requirement_files, briefing.workspace.root)
               if briefing.workspace is not None else [])
      briefing.required_ids = required_ids(instruction, files)
      if briefing.required_ids or files:
        await session.log(f"recon: {len(briefing.required_ids)} required IDs from the instruction and "
                          f"{len(files)} requirement-like file(s): {', '.join(briefing.required_ids[:20])}")
    except (taskbridge.Cancelled, asyncio.CancelledError):
      raise
    except Exception as exc:  # pylint: disable=broad-except
      await session.log(f"recon: required-ID extraction failed: {type(exc).__name__}: {str(exc)[:300]}")
  if briefing.workspace is not None and getattr(cfg, "docgraph", True):
    briefing.docgraph_index = await bounded("docgraph", probe_docgraph(briefing.workspace, cfg), "")
  if briefing.workspace is not None:
    await bounded("sources", probe_sources(briefing, instruction, cfg), None)
  return briefing


async def probe_sources(briefing: Briefing, instruction: str, cfg: Any) -> None:
  """Fills `briefing.sources_md` and `briefing.sources` with the documents that fit the model's window."""
  from stamp import sources  # pylint: disable=import-outside-toplevel

  budget, ws = sources.budget_chars(cfg), briefing.workspace
  if budget <= 0:
    return
  packed = await asyncio.wait_for(asyncio.to_thread(sources.pack, ws.root, ws.workdir, instruction, budget), 120)
  briefing.sources_md, briefing.sources = packed.text, packed.included
  await ws.session.log(f"recon: {len(packed.included)} source documents in the prompt ({len(packed.text)} of {budget} characters); "
                       f"left out: {', '.join(posixpath.basename(p) for p in packed.left_out[:20]) or 'none'}")


async def _value(value: Any) -> Any:
  return value


async def probe_docgraph(ws: Any, cfg: Any = None) -> str:
  """Builds the document graph over the mirror (`stamp.docgraph.build`) and returns its index markdown."""
  from stamp import docgraph  # pylint: disable=import-outside-toplevel

  timeout = float(getattr(cfg, "docgraph_timeout_sec", 240) or 240)
  out_dir = str(getattr(cfg, "out_dir", "") or "/tmp/stamp/out")
  try:
    graph = await asyncio.wait_for(
        asyncio.to_thread(docgraph.build, ws.root, ws.workdir, None, timeout), timeout=timeout + 60)
  except asyncio.TimeoutError:
    await ws.session.log(f"recon: docgraph gave up after {timeout + 60:.0f}s (one file hung); no document graph")
    return ""
  graph.save(os.path.join(out_dir, "docgraph.json"))
  files = sum(1 for n in graph.nodes.values() if n.kind == "file")
  await ws.session.log(
      f"recon: docgraph {files} files, {len(graph.nodes)} nodes, {len(graph.edges)} edges in {graph.built_sec:.1f}s"
      f"{' (partial)' if graph.partial else ''}, {len(graph.errors)} unreadable, {len(graph.skipped)} skipped; "
      f"-> {os.path.join(out_dir, 'docgraph.json')}"
  )
  return graph.index_markdown(DOCGRAPH_INDEX_CHARS)


# --- required IDs (plan 07 Task 1) ---------------------------------------------------------

ID_PATTERN = r"[A-Z]{1,4}-?\d{1,3}(?:\.\d{1,2})?[a-z]?"
ID_RE = re.compile(rf"\b{ID_PATTERN}\b")
_ID_FULL = re.compile(r"([A-Za-z]{1,4})-?(\d{1,3})((?:\.\d{1,2})?[a-zA-Z]?)")
_ID_END = r"(?![\w\-.]\w)"  # "C-01:" / "C-01 " / "C-01." end the token; "ASCE7-16" does not
REQUIREMENT_NAME = re.compile(r"requirement|criteri|checklist|register|comment|rfi", re.I)
_NOTE_HEADER = re.compile(r"^\s*(?:comments?|remarks?|notes?)\s*$", re.I)  # a notes column is not a register
# an ID column: `id`, `comment_id`, `RFI No.`, `item number`; not `reference` (it holds sheet/clause citations)
_ID_HEADER = re.compile(r"^\s*(?:id|no\.?|number|#)\s*$|\bid\b|_id\b|\bno\.?\s*$|\bnumber\s*$", re.I)
_ITEM_HEAD = re.compile(rf"^\s*(?:[-*+\u2022]|\d{{1,3}}[.)]|\(?[a-zA-Z]\))\s+[*_`\[(]*({ID_PATTERN}){_ID_END}")
_ROW_HEAD = re.compile(rf"^\s*\|\s*[*_`]*({ID_PATTERN})[*_`]*\s*\|")
_LINE_HEAD = re.compile(rf"^\s*[*_`]*({ID_PATTERN}){_ID_END}")
REQ_FILE_EXT = (".csv", ".xlsx", ".md", ".txt", ".docx")
MAX_REQ_FILES = 40
MAX_REQ_FILE_BYTES = 5 * 2**20
MAX_SCAN_FILES = 400  # csv/xlsx files whose header row is read to find requirement-like tables
MAX_ROWS = 5000
MAX_REQUIRED = 500


def normalize_id(token: str) -> str:
  """Comparison key for an ID: `c-01`, `C1` and `C-1` are the same row; other text is upper-cased."""
  tok = str(token or "").strip().strip("*_`[]()")
  m = _ID_FULL.fullmatch(tok)
  if m:
    return f"{m.group(1).upper()}-{int(m.group(2))}{m.group(3).lower()}"
  return tok.upper()


def id_family(token: str) -> str:
  """The family of an ID: its letter prefix plus whether it has three digits (`C-1`, `C-01`, `C-29` ->
  `C/12`; sheet `S-201` and `RFI-031` -> `S/3`, `RFI/3`), so drawing sheets and panel marks such as
  `S-01` never share a family; "" when `token` is not ID-shaped."""
  m = _ID_FULL.fullmatch(str(token or "").strip().strip("*_`"))
  return f"{m.group(1).upper()}/{'3' if len(m.group(2)) == 3 else '12'}" if m else ""


def _is_id(cell: Any) -> str:
  text = str(cell if cell is not None else "").strip().strip("*_`")
  return text if re.fullmatch(ID_PATTERN, text) else ""


def _instruction_ids(text: str) -> list[str]:
  """IDs at the head of a list item or in the first cell of a table row; code clauses never count."""
  from toolkit.engcalc import docgraph_extract as dx  # pylint: disable=import-outside-toplevel

  out: list[str] = []
  for line in (text or "").splitlines():
    m = _ITEM_HEAD.match(line) or _ROW_HEAD.match(line)
    if not m:
      continue
    s, e = m.span(1)
    if any(r.kind in ("clause", "csi") and r.start < e and s < r.end for r in dx.extract_refs(line)):
      continue
    out.append(m.group(1))
  return out


def _text_ids(text: str) -> list[str]:
  """IDs at the head of a list item, a table row or a line of a requirement-like text file."""
  out: list[str] = []
  for line in (text or "").splitlines():
    m = _ITEM_HEAD.match(line) or _ROW_HEAD.match(line) or _LINE_HEAD.match(line)
    if m:
      out.append(m.group(1))
  return out


def _table_ids(rows: Any) -> list[str]:
  """IDs in the first column and every id-named column of a table (first non-empty row = header)."""
  out: list[str] = []
  cols: set[int] = {0}
  header_seen = False
  for n, row in enumerate(rows):
    if n >= MAX_ROWS:
      break
    cells = ["" if c is None else str(c) for c in (row or [])]
    if not any(c.strip() for c in cells):
      continue
    if not header_seen:
      header_seen = True
      if not _is_id(cells[0]):
        cols |= {i for i, c in enumerate(cells) if _ID_HEADER.search(c)}
        continue
    for i in sorted(cols):
      if i < len(cells) and _is_id(cells[i]):
        out.append(_is_id(cells[i]))
  return out


def _read_rows(path: str) -> list[list[list[Any]]]:
  """Tables of a csv/xlsx/docx file (one list of rows per sheet/table); [] for other files."""
  ext = posixpath.splitext(path)[1].lower()
  if ext == ".csv":
    import csv  # pylint: disable=import-outside-toplevel

    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
      return [[row for _, row in zip(range(MAX_ROWS + 1), csv.reader(fh))]]
  if ext == ".xlsx":
    import openpyxl  # pylint: disable=import-outside-toplevel

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
      return [[list(r) for _, r in zip(range(MAX_ROWS + 1), ws.iter_rows(values_only=True))] for ws in wb.worksheets]
    finally:
      wb.close()
  if ext == ".docx":
    import docx  # pylint: disable=import-outside-toplevel

    doc = docx.Document(path)
    return [[[c.text for c in r.cells] for r in t.rows] for t in doc.tables]
  return []


def _header(path: str) -> list[str]:
  try:
    for table in _read_rows_head(path):
      for row in table:
        cells = [str(c) for c in row if c is not None and str(c).strip()]
        if cells:
          return cells
  except Exception:  # pylint: disable=broad-except
    return []
  return []


def _read_rows_head(path: str) -> list[list[list[Any]]]:
  ext = posixpath.splitext(path)[1].lower()
  if ext == ".csv":
    import csv  # pylint: disable=import-outside-toplevel

    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
      return [[row for _, row in zip(range(3), csv.reader(fh))]]
  if ext == ".xlsx":
    import openpyxl  # pylint: disable=import-outside-toplevel

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
      return [[list(r) for _, r in zip(range(3), ws.iter_rows(values_only=True))] for ws in wb.worksheets]
    finally:
      wb.close()
  return []


def requirement_files(root: str) -> list[tuple[str, str]]:
  """`(rel, local)` for requirement/criteria/checklist/register/comment/RFI files in the mirror at `root`.

  A file qualifies by its name, or (csv/xlsx) by a header cell such as `requirement` or `comment_id`
  (a bare `comments`/`remarks` notes column does not count). Templates are skipped: their rows are
  examples, not the task's IDs. Sorted by path, at most `MAX_REQ_FILES`.
  """
  found: list[tuple[str, str]] = []
  scanned = 0
  if not root or not os.path.isdir(root):
    return found
  for dirpath, dirnames, filenames in os.walk(root):
    dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS and not paths.deny(d))
    for name in sorted(filenames):
      ext = posixpath.splitext(name)[1].lower()
      if ext not in REQ_FILE_EXT or "template" in name.lower() or "template" in dirpath[len(root):].lower():
        continue
      local = os.path.join(dirpath, name)
      rel = os.path.relpath(local, root).replace(os.sep, "/")
      if paths.deny(rel):
        continue
      try:
        if os.path.getsize(local) > MAX_REQ_FILE_BYTES:
          continue
      except OSError:
        continue
      named = bool(REQUIREMENT_NAME.search(name))
      if not named and ext in (".csv", ".xlsx") and scanned < MAX_SCAN_FILES:
        scanned += 1
        named = any(REQUIREMENT_NAME.search(c) and not _NOTE_HEADER.match(c) for c in _header(local))
      if named:
        found.append((rel, local))
  found.sort()
  return found[:MAX_REQ_FILES]


def file_ids(local: str) -> list[str]:
  """IDs a requirement-like file enumerates (first/id columns of its tables, list/row/line heads of text)."""
  ext = posixpath.splitext(local)[1].lower()
  out: list[str] = []
  if ext in (".csv", ".xlsx", ".docx"):
    for table in _read_rows(local):
      out.extend(_table_ids(table))
  text = ""
  if ext in (".md", ".txt"):
    with open(local, encoding="utf-8", errors="replace") as fh:
      text = fh.read(MAX_REQ_FILE_BYTES)
  elif ext == ".docx":
    import docx  # pylint: disable=import-outside-toplevel

    text = "\n".join(p.text for p in docx.Document(local).paragraphs)
  heads = _text_ids(text)
  # a lone line-head ID is a title ("RFI-031 Response ..."), not an enumeration: keep a family only
  # when the text lists at least two distinct IDs of it
  counts: dict[str, set[str]] = {}
  for tok in heads:
    counts.setdefault(id_family(tok), set()).add(normalize_id(tok))
  out.extend(tok for tok in heads if len(counts[id_family(tok)]) >= 2)
  return out


def required_ids(instruction: str, files: Any = ()) -> list[str]:
  """The IDs the task enumerates, in order, deduplicated by `normalize_id`.

  Instruction: only IDs at the head of a list item or in the first cell of a table row (prose
  mentions such as "see S-201" and code clauses such as `ACI318` never count). Files (from
  `requirement_files`): first/id columns and line heads; sheet numbers count there because the
  file itself lists them as rows.
  """
  ids = _instruction_ids(instruction)
  for _, local in files or ():
    try:
      ids.extend(file_ids(local))
    except Exception:  # pylint: disable=broad-except
      continue
  seen: dict[str, str] = {}
  for tok in ids:
    seen.setdefault(normalize_id(tok), tok)
    if len(seen) >= MAX_REQUIRED:
      break
  return list(seen.values())
