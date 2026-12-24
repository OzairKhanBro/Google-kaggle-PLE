"""Verification (spec section 4): deterministic acceptance gate, world-mode snapshot
gate, fresh-context LLM verifier, and the Finalize fixups.

- `acceptance(session, ws, deliverables)`: every listed path, literally as written
  (including the `/filesystem/filesystem/...` quirk), is probed in one `exec`
  (directory: non-empty; file: `stat -c %s` > 0). Then by extension: `.zip` is
  tested and listed in the task container, `.py` is byte-compiled there, and
  `.xlsx/.docx/.ifc/.pdf/.dxf/.md/.csv/.json/.txt` are pulled harness-side and
  checked with `toolkit.engcalc.selfcheck.check`. A file (or a zip member) that
  opens but holds only headers or filler is `placeholder`. Never raises.
- **[plan 07 T1]** register-ID completeness: when `required_ids` (from recon) or
  hard ledger rows are given, every register-like table among the deliverables
  (csv/xlsx/md/docx, also inside a zip) is read harness-side; an ID the task
  enumerates whose family (letter prefix and digit count) the register lists but
  which is absent, or a hard ledger row missing from a ledger export
  (`Register.from_ledger` headers), turns the item `incomplete` with
  `missing IDs: ...` (at most `MAX_MISSING` listed). Knob `STAMP_REGISTER_IDS`.
- `snapshot(session, roots)` / `world_acceptance(session, briefing, before)`:
  one `find -printf` over the deliverable roots; passes when a file under a root
  changed (or an MCP write happened) and `session.final_message` is non-empty
  and names each root that changed.
- `stage(ws, deliverables)`: refreshes the mirror from the container and unpacks
  zips, so the verifier can open what was delivered with `hpython`.
- `verifier(agent, briefing, ledger, deliverables, deadline)`: fresh history,
  role `ro` with a read-only ledger, input is every hard ledger row with the
  builder's claim, its check and any change made after planning, plus the
  briefing and the acceptance listing; the model ends with a `report_verdict`
  tool call, with `PASS`/`GAPS` text parsing as the fallback.
- `repair_zips(session, deliverables)`: moves members stored under the zip's own absolute path to the top of the zip
  and takes over files next to the zip that were changed after it was made.
- `finalize(session, ws, deliverables)`: repairs the zips and builds a missing `.zip` deliverable
  from the files in its directory (or `output/`); never touches `final_message`.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import posixpath
import re
import shutil
import tempfile
import time
import zipfile
from typing import Any

from stamp import taskbridge
from stamp.context import History
from stamp.tools import ToolResult, sq

STAT_MARK = "__STAMP_STAT__"
READ_LIMIT = 10_000_000  # one `read_file` returns at most this many bytes
MAX_CHANGED = 50
CONTAINER_EXT = {".zip", ".py"}
PULL_EXT = {".xlsx", ".docx", ".ifc", ".pdf", ".dxf", ".md", ".csv", ".json", ".txt"}
TABLE_EXT = {".xlsx", ".csv", ".md", ".docx"}
MAX_MISSING = 30
MAX_ZIP_TABLES = 30
REGISTER_NAME = re.compile(
    r"register|requirement|criteri|checklist|comment|rfi|disposition|response|matrix|log\b|log[_.\-]|tracker|compliance",
    re.I)

ZIP_CHECK = ("python3 -c \"import zipfile,sys; z=zipfile.ZipFile(sys.argv[1]); print(z.testzip()); "
             "print('\\n'.join(z.namelist()))\" {path}")
ZIP_BUILD = (
    "python3 -c \"import os,sys,zipfile; d,out=sys.argv[1],os.path.abspath(sys.argv[2]); "
    "fs=[os.path.join(r,f) for r,_,n in os.walk(d) for f in n if f[0]!='.' and os.path.abspath(os.path.join(r,f))!=out]; "
    "sys.exit(3) if not fs else None; z=zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED); "
    "[z.write(f,os.path.relpath(f,d)) for f in fs]; z.close(); print(len(fs))\" {dir} {zip}")

# Runs in the task container: argv[1] = zip. Prints "<members moved to the top> <members replaced by a newer file>".
ZIP_REPAIR = """
import os, sys, zipfile
out = os.path.abspath(sys.argv[1]); d = os.path.dirname(out); own = d.strip("/") + "/"
data, moved, newer, made = {}, 0, 0, os.path.getmtime(out)
with zipfile.ZipFile(out) as z:
    infos = [i for i in z.infolist() if not i.is_dir()]
    if sum(i.file_size for i in infos) > 500e6: sys.exit("too large")
    for i in infos:
        name, body = i.filename, z.read(i)
        if name.startswith(own): name = name[len(own):]; moved += 1
        loose = os.path.join(d, name)
        if ".." not in name.split("/") and os.path.isfile(loose) and os.path.getmtime(loose) > made:
            now = open(loose, "rb").read()
            if now and now != body and (body[:2] == b"PK") == (now[:2] == b"PK"): body = now; newer += 1
        data[name] = body
if moved or newer:
    with zipfile.ZipFile(out + ".tmp", "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in data.items(): z.writestr(name, body)
    os.replace(out + ".tmp", out)
print(moved, newer)
"""

_VERDICT = r"^[\s*#`_>]*(?:(?:final\s+)?verdict[\s*`_]*[:\-][\s*`_]*)?(pass(?:ed)?|gaps?)"
_VERDICT_FIRST = re.compile(_VERDICT + r"(?![\w/])", re.I)
_VERDICT_LATER = re.compile(_VERDICT + r"[\s*`_.:]*$", re.I)  # after some prose only a line that is nothing but the verdict

VERDICT_INSTRUCTION = """
## How to report
When you have finished checking, call the `report_verdict` tool exactly once: `passed=true` with an empty
`gaps` list when everything holds, otherwise `passed=false` with one string per gap ("file (line/cell/page):
what is wrong; what would fix it"), hard-constraint violations first. If you cannot call tools, reply with
`PASS` or `GAPS` on the first line as described above."""

REPORT_VERDICT_SCHEMA = {
    "type": "function",
    "function": {
        "name": "report_verdict",
        "description": "Record the verification verdict. Call once, at the end.",
        "parameters": {
            "type": "object",
            "properties": {
                "passed": {"type": "boolean", "description": "true only when every check holds"},
                "gaps": {"type": "array", "items": {"type": "string"},
                         "description": "one entry per gap: file (line/cell/page), problem, fix"},
            },
            "required": ["passed", "gaps"],
        },
    },
}


@dataclasses.dataclass
class Report:
  """Acceptance result: `items` are `(path, status, detail)` with status `ok` or a failure word."""

  ok: bool
  items: list[tuple[str, str, str]]
  members: dict[str, list[str]] = dataclasses.field(default_factory=dict)  # zip path -> member names
  staged: dict[str, str] = dataclasses.field(default_factory=dict)  # zip path -> harness-side unpacked copy

  def listing_md(self) -> str:
    lines = []
    for path, status, detail in self.items:
      lines.append(f"- {path}: {status}" + (f" ({detail})" if detail else ""))
      if path in self.staged:
        lines.append(f"    unpacked for you at {self.staged[path]} (harness-side: open it with hpython)")
      for name in self.members.get(path, [])[:200]:
        lines.append(f"    - {name}")
    return "\n".join(lines) if lines else "- (none)"


@dataclasses.dataclass
class Gaps:
  passed: bool
  items: list[str]


# --- deterministic acceptance ----------------------------------------------------------------------


async def acceptance(session: Any, ws: Any, deliverables: list[str], cfg: Any = None,
                     required_ids: Any = (), ledger: Any = None, required_files: Any = ()) -> Report:
  """Checks every listed path literally; never raises (failures become `error:` details).

  A zip that lacks a name in `required_files` (recon) is `partial`.
  `required_ids` (recon's `briefing.required_ids`) and `ledger` drive the register-ID check
  (module docstring); it is skipped when `cfg.register_ids` is off.
  """
  paths = list(deliverables)
  if not paths:
    return Report(True, [])
  workdir = str(getattr(session, "workdir", "") or "/")
  try:
    probes = await _probe(session, [_abs(p, workdir) for p in paths])
  except taskbridge.Cancelled:
    raise
  except Exception as exc:  # pylint: disable=broad-except
    detail = f"error: probe failed: {type(exc).__name__}: {str(exc)[:200]}"
    return Report(False, [(p, "error", detail) for p in paths])
  items: list[tuple[str, str, str]] = []
  members: dict[str, list[str]] = {}
  for n, path in enumerate(paths):
    kind, size = probes.get(n, ("error", 0))
    full = _abs(path, workdir)
    try:
      status, detail = await _check_one(session, ws, path, full, kind, size, members)
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      status, detail = "error", f"error: {type(exc).__name__}: {str(exc)[:200]}"
    items.append((path, status, detail))
  for n, path in enumerate(paths):
    if path in members and required_files:  # a zip that opens: does it hold every file the instruction names?
      held = {posixpath.basename(m).lower() for m in members[path]}
      lacking = [f for f in required_files if f.lower() not in held]
      if lacking:
        items[n] = (path, "partial", f"{len(members[path])} members; not in the zip: {', '.join(lacking[:MAX_MISSING])}")
  if getattr(cfg, "register_ids", True) and (list(required_ids or ()) or _hard_ids(ledger)):
    try:
      await _register_gate(session, ws, paths, probes, items, workdir, list(required_ids or ()), ledger)
    except taskbridge.Cancelled:
      raise
    except Exception:  # pylint: disable=broad-except
      pass  # the register check is advisory; a reader failure never fails the gate
  return Report(all(s == "ok" for _, s, _ in items), items, members)


async def _probe(session: Any, fulls: list[str]) -> dict[int, tuple[str, int]]:
  """One exec: `<index> dir <n>|file <bytes>|missing` per path."""
  parts = [f": {STAT_MARK}"]
  for n, full in enumerate(fulls):
    q = sq(full)
    parts.append(
        f"if [ -d {q} ]; then echo \"{n} dir $(find {q} -mindepth 1 -type f 2>/dev/null | head -1 | wc -l)\"; "
        f"elif [ -f {q} ]; then echo \"{n} file $(stat -c %s {q} 2>/dev/null || wc -c < {q})\"; "
        f"else echo \"{n} missing\"; fi")
  result = await session.exec("; ".join(parts), timeout_sec=60)
  out: dict[int, tuple[str, int]] = {}
  for line in str(result.get("output") or "").splitlines():
    m = re.match(r"\s*(\d+)\s+(dir|file|missing)\s*(\d*)", line)
    if m:
      out[int(m.group(1))] = (m.group(2), int(m.group(3) or 0))
  return out


async def _check_one(session, ws, path, full, kind, size, members) -> tuple[str, str]:
  if kind == "missing":
    return "missing", ""
  if kind == "error":
    return "error", "error: not probed"
  if kind == "dir" or path.endswith("/"):
    return ("ok", "directory with files") if size > 0 else ("empty", "directory has no files")
  if size <= 0:
    return "empty", "0 bytes"
  ext = posixpath.splitext(path)[1].lower()
  if ext == ".zip":
    return await _check_zip(session, ws, path, full, size, members)
  if ext == ".py":
    return await _check_py(session, full)
  if ext in PULL_EXT:
    return await _check_pulled(session, ws, full, ext, size)
  return "ok", f"{size} bytes"


async def _check_zip(session, ws, path, full, size, members) -> tuple[str, str]:
  r = await session.exec(ZIP_CHECK.format(path=sq(full)), timeout_sec=120)
  out = str(r.get("output") or "")
  lines = [ln for ln in out.splitlines() if ln.strip()]
  if int(r.get("exit_code") or 0) != 0 or not lines:
    return "error", f"error: not a readable zip: {out.strip()[:200]}"
  first, names = lines[0].strip(), [ln.strip() for ln in lines[1:]]
  if first != "None":
    return "error", f"error: corrupt member {first}"
  members[path] = names
  if not names:
    return "empty", "zip has no members"
  try:
    with tempfile.TemporaryDirectory(prefix="stamp-zip-") as tmp:
      local = await _local_copy(session, ws, full, ".zip", size, tmp)
      stubs = await asyncio.to_thread(_zip_stubs, local, tmp) if local else []
  except taskbridge.Cancelled:
    raise
  except Exception:  # pylint: disable=broad-except
    stubs = []  # the content test is advisory; the archive itself opened
  if stubs:
    return "placeholder", f"{len(names)} members; unfinished: " + "; ".join(stubs[:8])
  return "ok", f"{len(names)} members"


def _zip_stubs(local: str, tmp: str) -> list[str]:
  """`name (reason)` for each member that opens but is still a skeleton."""
  from toolkit.engcalc import selfcheck

  out = []
  with zipfile.ZipFile(local) as z:
    infos = [i for i in z.infolist() if not i.is_dir() and i.file_size <= READ_LIMIT]
    for n, info in enumerate(infos[:MAX_ZIP_TABLES]):
      copy = os.path.join(tmp, f"stub{n}{posixpath.splitext(info.filename)[1].lower()}")
      with open(copy, "wb") as fh:
        fh.write(z.read(info))
      reason = selfcheck.placeholder(copy)
      if reason:
        out.append(f"{info.filename} ({reason})")
  return out


async def _check_py(session, full) -> tuple[str, str]:
  r = await session.exec(f"python3 -m py_compile {sq(full)}", timeout_sec=60)
  if int(r.get("exit_code") or 0) != 0:
    return "error", f"error: does not compile: {str(r.get('output') or '').strip()[-300:]}"
  return "ok", "compiles"


async def _local_copy(session, ws, full, ext, size, tmp) -> str | None:
  """A harness-side copy of the container's `full`: `read_file` into `tmp`, or for a file over
  `READ_LIMIT` a pull into the mirror; None when neither works. The mirror is otherwise left alone:
  it may hold work the builder has not pushed yet."""
  if size > READ_LIMIT and ws is not None and hasattr(ws, "local") and hasattr(ws, "pull"):
    try:
      note = await ws.pull(full)
      local = ws.local(full) if not str(note).startswith("error:") else None
      if local and os.path.isfile(local):
        return local
    except taskbridge.Cancelled:
      raise
    except Exception:  # pylint: disable=broad-except
      pass
  if size > READ_LIMIT:
    return None
  data = await session.read_file(full)
  copy = os.path.join(tmp, f"deliverable{len(os.listdir(tmp))}{ext}")
  with open(copy, "wb") as fh:
    fh.write(data)
  return copy


async def _check_pulled(session, ws, full, ext, size) -> tuple[str, str]:
  from toolkit.engcalc import selfcheck  # local: heavy optional imports stay out of module load

  with tempfile.TemporaryDirectory(prefix="stamp-accept-") as tmp:
    local = await _local_copy(session, ws, full, ext, size, tmp)
    if local is None:
      return "ok", f"{size} bytes (too large for a harness-side check)"
    ok, detail = selfcheck.check(local)
    stub = selfcheck.placeholder(local) if ok else ""
  if stub:
    return "placeholder", stub
  return ("ok", detail) if ok else ("error", f"error: {detail}")


# --- register-ID completeness (plan 07 Task 1) ----------------------------------------------------


def _hard_ids(ledger: Any) -> list[str]:
  rows = getattr(ledger, "rows", None) or []
  out = []
  for r in rows:
    get = r.get if hasattr(r, "get") else (lambda k, _r=r: getattr(_r, k, None))
    if get("hard") and str(get("id") or "").strip():
      out.append(str(get("id")).strip())
  return out


def _md_tables(text: str) -> list[list[list[str]]]:
  tables: list[list[list[str]]] = []
  cur: list[list[str]] = []
  for line in text.splitlines():
    if line.strip().startswith("|"):
      cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
      if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
        cur.append([c.replace("\\|", "|") for c in cells])
    elif cur:
      tables.append(cur)
      cur = []
  if cur:
    tables.append(cur)
  return tables


def _tables(local: str, ext: str) -> list[list[list[Any]]]:
  """Tables of a harness-side file: the recon readers for csv/xlsx/docx, `|` tables for markdown."""
  from stamp import recon  # local: recon imports the model client

  if ext == ".md":
    with open(local, encoding="utf-8", errors="replace") as fh:
      return _md_tables(fh.read(READ_LIMIT))
  return recon._read_rows(local)  # pylint: disable=protected-access


def _header_row(table: list[list[Any]]) -> list[str]:
  for row in table:
    cells = ["" if c is None else str(c).strip() for c in (row or [])]
    if any(cells):
      return cells
  return []


def _is_ledger_export(header: list[str]) -> bool:
  from toolkit.engcalc.register import HEADERS

  want = [h.lower() for h in HEADERS[:3]]
  return [h.lower() for h in header[:3]] == want


def _register_like(name: str, table: list[list[Any]]) -> bool:
  from stamp import recon

  header = _header_row(table)
  return (bool(REGISTER_NAME.search(posixpath.basename(name))) or _is_ledger_export(header)
          or any(recon._ID_HEADER.search(c) for c in header if c))  # pylint: disable=protected-access


async def _register_ids(session: Any, ws: Any, path: str, full: str = "", size: int = 0,
                        tmp: str = "") -> list[tuple[str, list[list[Any]]]]:
  """`(name, table)` for each register-like table of a deliverable (a file, or the members of a zip)."""
  ext = posixpath.splitext(path)[1].lower()
  if ext not in TABLE_EXT and ext != ".zip":
    return []
  local = await _local_copy(session, ws, full or path, ext, size, tmp)
  if local is None:
    return []
  found: list[tuple[str, list[list[Any]]]] = []
  if ext == ".zip":
    with zipfile.ZipFile(local) as z:
      members = [i for i in z.infolist() if posixpath.splitext(i.filename)[1].lower() in TABLE_EXT
                 and not i.is_dir() and i.file_size <= READ_LIMIT][:MAX_ZIP_TABLES]
      for n, info in enumerate(members):
        mext = posixpath.splitext(info.filename)[1].lower()
        copy = os.path.join(tmp, f"member{n}{mext}")
        with open(copy, "wb") as fh:
          fh.write(z.read(info))
        try:
          found += [(info.filename, t) for t in _tables(copy, mext) if _register_like(info.filename, t)]
        except Exception:  # pylint: disable=broad-except
          continue
    return found
  return [(path, t) for t in _tables(local, ext) if _register_like(path, t)]


async def _register_gate(session, ws, paths, probes, items, workdir, required, ledger) -> None:
  """Turns `ok` register deliverables `incomplete` when enumerated IDs or hard ledger rows are missing."""
  from stamp import recon

  per_item: dict[int, list[tuple[str, list[list[Any]]]]] = {}
  with tempfile.TemporaryDirectory(prefix="stamp-register-") as tmp:
    for n, path in enumerate(paths):
      if items[n][1] not in ("ok", "placeholder") or probes.get(n, ("", 0))[0] != "file":
        continue
      tables = await _register_ids(session, ws, path, _abs(path, workdir), probes[n][1], tmp)
      if tables:
        per_item[n] = tables
  if not per_item:
    return
  written: set[str] = set()  # every ID-shaped token in any register (presence is lenient)
  for tables in per_item.values():
    for _, table in tables:
      for row in table:
        for cell in row or ():
          written |= {recon.normalize_id(t) for t in recon.ID_RE.findall("" if cell is None else str(cell))}
  hard = _hard_ids(ledger)
  for n, tables in per_item.items():
    families: set[str] = set()
    missing: list[str] = []
    for _, table in tables:
      families |= {recon.id_family(t) for t in recon._table_ids(table)}  # pylint: disable=protected-access
      if hard and _is_ledger_export(_header_row(table)):
        keys = {str(r[0] if r else "").strip().upper() for r in table[1:] if r}
        missing += [h for h in hard if h.upper() not in keys]
    families.discard("")
    missing += [r for r in required if recon.id_family(r) in families and recon.normalize_id(r) not in written]
    missing = list(dict.fromkeys(missing))
    if missing:
      shown = ", ".join(missing[:MAX_MISSING]) + (f" (+{len(missing) - MAX_MISSING} more)"
                                                   if len(missing) > MAX_MISSING else "")
      stub = f"; {items[n][2]}" if items[n][1] == "placeholder" else ""
      items[n] = (items[n][0], "incomplete", f"missing IDs: {shown}{stub}")


# --- world mode ------------------------------------------------------------------------------------


async def snapshot(session: Any, roots: list[str]) -> dict[str, tuple[int, float]]:
  """`{path: (size, mtime)}` for every file under `roots`, from one `find -printf` exec."""
  roots = [r for r in roots if r]
  if not roots:
    return {}
  workdir = str(getattr(session, "workdir", "") or "/")
  targets = " ".join(sq(_abs(r, workdir)) for r in roots)
  out: dict[str, tuple[int, float]] = {}
  try:
    r = await session.exec(f"find {targets} -type f -printf '%s %T@ %p\\n' 2>/dev/null", timeout_sec=120)
  except taskbridge.Cancelled:
    raise
  except Exception:  # pylint: disable=broad-except
    return out
  for line in str(r.get("output") or "").splitlines():
    m = re.match(r"\s*(\d+)\s+([\d.]+)\s+(.+)$", line)
    if m:
      out[m.group(3)] = (int(m.group(1)), float(m.group(2)))
  return out


async def world_acceptance(session: Any, briefing: Any, snapshot_before: dict[str, tuple[int, float]],
                           toolbox: Any = None, mcp_writes: int = 0) -> Report:
  """Passes when a listed root changed or an MCP write happened, and the final message names what changed."""
  roots = list(getattr(briefing, "deliverables", None) or [])
  workdir = str(getattr(session, "workdir", "") or "/")
  writes = int(mcp_writes or 0) + int(getattr(toolbox, "mcp_writes", 0) or 0)
  after = await snapshot(session, roots)
  before = dict(snapshot_before or {})
  changed = sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))
  final = str(getattr(session, "final_message", "") or "").strip()
  items: list[tuple[str, str, str]] = []
  ok = bool(final) and (bool(changed) or writes > 0)
  for root in roots:
    full = _abs(root, workdir).rstrip("/")
    under = [p for p in changed if p == full or p.startswith(full + "/")]
    if under:
      shown = ", ".join(under[:MAX_CHANGED]) + (f" (+{len(under) - MAX_CHANGED} more)" if len(under) > MAX_CHANGED else "")
      if final and root not in final and full not in final:
        ok = False
        items.append((root, "unreported", f"{len(under)} changed file(s) not mentioned in the final message: {shown}"))
      else:
        items.append((root, "ok", f"{len(under)} changed file(s): {shown}"))
    else:
      items.append((root, "untouched", "no file changed under this root"))
  if writes:
    items.append(("(mcp)", "ok", f"{writes} MCP call(s) that change app state"))
  if not final:
    items.append(("(final_message)", "empty", "final message is empty"))
  return Report(ok, items)


# --- fresh-context verifier ----------------------------------------------------------------------


STAGE_DIR = "_stamp_verify"
STAGE_LIMIT = 200 * 2**20


async def stage(ws: Any, deliverables: list[str]) -> dict[str, str]:
  """Pulls each file deliverable into the mirror and unpacks zips; returns `{zip path: unpacked dir}`."""
  staged: dict[str, str] = {}
  if ws is None or not hasattr(ws, "pull") or not hasattr(ws, "local"):
    return staged
  for n, path in enumerate(deliverables):
    if path.endswith("/") or not posixpath.splitext(path)[1]:
      continue
    try:
      if str(await ws.pull(path)).startswith("error:"):
        continue
      local = ws.local(path)
      if path.lower().endswith(".zip") and local:
        target = os.path.join(ws.root, STAGE_DIR, f"{n}-{posixpath.basename(path)[:-4]}")
        if await asyncio.to_thread(_unpack, local, target):
          staged[path] = target
    except taskbridge.Cancelled:
      raise
    except Exception:  # pylint: disable=broad-except
      continue  # the verifier still has read_file on the container copy
  return staged


def _unpack(local: str, target: str) -> bool:
  shutil.rmtree(target, ignore_errors=True)
  with zipfile.ZipFile(local) as z:
    if sum(i.file_size for i in z.infolist()) > STAGE_LIMIT:
      return False
    z.extractall(target)  # ZipFile drops absolute paths and `..`
  return True


class _VerifierTools:
  """Wraps the phase toolbox with the `report_verdict` tool for the verifier role."""

  def __init__(self, inner: Any):
    self.inner = inner
    self.verdict: Gaps | None = None

  def schemas(self, role: Any) -> list[dict[str, Any]]:
    return list(self.inner.schemas(role)) + [REPORT_VERDICT_SCHEMA]

  async def call(self, name: str, args: Any, deadline: float) -> Any:
    if name == "report_verdict":
      self.verdict = verdict_from_args(args)
      return ToolResult("verdict recorded")
    if name == "ledger" and str((args if isinstance(args, dict) else {}).get("action") or "list").lower() != "list":
      return ToolResult("error: the ledger is read-only for the verifier; report the problem as a gap")
    return await self.inner.call(name, args, deadline)

  def __getattr__(self, name: str) -> Any:
    return getattr(self.inner, name)


def verdict_from_args(args: Any) -> Gaps:
  """`Gaps` from `report_verdict` arguments (dict, or a JSON string)."""
  if isinstance(args, str):
    try:
      args = json.loads(args)
    except ValueError:
      return Gaps(False, [f"unparseable verdict: {args[:500]}"])
  if not isinstance(args, dict):
    return Gaps(False, ["unparseable verdict"])
  raw = args.get("gaps")
  if isinstance(raw, str):
    raw = [raw] if raw.strip() else []
  items = [_gap_text(g) for g in (raw if isinstance(raw, list) else []) if _gap_text(g)]
  passed = bool(args.get("passed")) and not items
  if not passed and not items:
    items = ["verifier reported failure without naming a gap"]
  return Gaps(passed, items)


def _gap_text(gap: Any) -> str:
  if isinstance(gap, dict):
    where = " ".join(str(gap[k]) for k in ("requirement_id", "file", "line", "cell", "page") if gap.get(k) not in (None, ""))
    what = " ".join(str(gap[k]) for k in ("problem", "fix") if gap.get(k) not in (None, ""))
    return (f"{where}: {what}" if where and what else where or what).strip()
  return str(gap).strip()


def parse_verdict(text: str) -> Gaps | None:
  """`PASS`/`GAPS` text fallback; None when the reply holds no verdict.

  Prose without a verdict once reached the builder as a gap ("I have not yet produced any deliverables"),
  which sent it after a problem that did not exist.
  """
  lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.strip()]
  at, word = next(((n, m.group(1).lower()) for n, ln in enumerate(lines)
                   if (m := (_VERDICT_LATER if n else _VERDICT_FIRST).match(ln))), (0, ""))
  if word.startswith("pass"):
    return Gaps(True, [])
  if word:
    items: list[str] = []
    for ln in lines[at + 1:]:
      m = re.match(r"^\s*(?:\d+[.)]|[-*•])\s+(.*)$", ln)
      if m:
        items.append(m.group(1).strip())
      elif items:
        items[-1] = (items[-1] + " " + ln.strip()).strip()
      else:
        items.append(ln.strip())
    return Gaps(False, items or ["GAPS reported without detail"])
  return None


def hard_rows_md(ledger: Any) -> str:
  """Every hard row for the verifier: the builder's claim is shown, never used to leave a row out."""
  rows = [r for r in (getattr(ledger, "rows", None) or []) if r.get("hard")]
  if not rows:
    return "(no hard constraints in the ledger; derive them from the instruction yourself)"
  lines = ["The status and evidence are the builder's own claims. Recompute each row, `met` ones included.",
           "| id | claimed | requirement | required | provided | source | evidence |", "|---|---|---|---|---|---|---|"]
  for r in rows:
    lines.append(f"| {r.get('id', '')} | {r.get('status', '')} | {_cell(r.get('text', ''), 200)} | "
                 f"{_cell(r.get('required', ''), 40)} | {_cell(r.get('provided', ''), 40)} | "
                 f"{_cell(r.get('source', ''), 60)} | {_cell(r.get('evidence', ''), 160)} |")
  checks = [f"- {r.get('id', '')}: `{_cell(r.get('check_code'), 300)}`" for r in rows if r.get("check_code")]
  if checks:
    lines += ["", "Checks the builder's side wrote (a check that cannot fail proves nothing):", *checks]
  changed = getattr(ledger, "amendments", None) or {}
  if changed:
    lines += ["", "Changed after planning; confirm each against the source document:"]
    lines += [f"- {row_id}: {_cell(note, 300)}" for row_id, notes in changed.items() for note in notes]
  return "\n".join(lines)


async def verifier(agent: Any, briefing: Any, ledger: Any, deliverables: list[str], deadline: float,
                   acceptance_report: Any = None) -> Gaps | None:
  """Runs the read-only verifier on a fresh history; returns `Gaps(passed, items)`, or None without a verdict."""
  from stamp import prompts  # local: keeps the import graph acyclic with orchestrator

  cfg, session = agent.cfg, agent.session
  if getattr(agent.history, "task", None) is not None or getattr(agent.history, "messages", None):
    fresh = History(cfg)
    fresh.notes = list(getattr(agent.history, "notes", []) or [])
    fresh.ledger_text = str(getattr(agent.history, "ledger_text", "") or "")
    agent.history = fresh
  agent.history.ledger_text = hard_rows_md(ledger)
  listing = acceptance_report.listing_md() if hasattr(acceptance_report, "listing_md") else _plain_listing(
      acceptance_report, deliverables)
  system = prompts.render(
      prompts.VERIFIER_SYSTEM, workdir=getattr(session, "workdir", "/"),
      time_total_min=max(1, int((deadline - time.monotonic()) // 60)), deliverables=prompts.bullet(deliverables))
  user = prompts.render(prompts.VERIFIER, briefing=_md(briefing), ledger=hard_rows_md(ledger),
                        deliverables=listing, instruction=getattr(session, "instruction", "")) + VERDICT_INSTRUCTION
  tools = _VerifierTools(agent.toolbox)
  original = agent.toolbox
  agent.toolbox = tools

  def stop_when(reply: Any) -> bool:
    for call in getattr(reply, "tool_calls", None) or []:
      if getattr(call, "name", "") == "report_verdict":
        tools.verdict = verdict_from_args(getattr(call, "arguments", {}))
        return True
    return False

  try:
    text = await agent.run(system, user, role="ro", effort=getattr(cfg, "effort_verify", "high"),
                           deadline=deadline, stop_when=stop_when, phase="verify",
                           wrap_up=prompts.VERIFIER_WRAP_UP)
  finally:
    agent.toolbox = original
  return tools.verdict if tools.verdict is not None else parse_verdict(text)


def _plain_listing(report: Any, deliverables: list[str]) -> str:
  status = {p: (s, d) for p, s, d in (getattr(report, "items", None) or [])}
  members = getattr(report, "members", None) or {}
  lines = []
  for p in deliverables:
    s, d = status.get(p, ("not checked", ""))
    lines.append(f"- {p}: {s}" + (f" ({d})" if d else ""))
    lines.extend(f"    - {m}" for m in members.get(p, [])[:200])
  return "\n".join(lines) if lines else "- (none)"


# --- finalize ------------------------------------------------------------------------------------


async def repair_zips(session: Any, deliverables: list[str]) -> list[str]:
  """Fixes two packing slips without the model; returns one line per repaired zip. Never raises.

  `zip -r x.zip /abs/dir/a.xlsx` stores `abs/dir/a.xlsx`, where nobody looks for `a.xlsx`; and a file that was
  rebuilt after the zip was made is not in the zip.
  """
  notes: list[str] = []
  workdir = posixpath.normpath(str(getattr(session, "workdir", "") or "/"))
  for path in deliverables:
    if not path.lower().endswith(".zip"):
      continue
    full = sq(_abs(path, workdir))
    try:
      r = await session.exec(f"[ ! -s {full} ] || python3 -c {sq(ZIP_REPAIR)} {full}", timeout_sec=120)
      m = re.fullmatch(r"(\d+) (\d+)", str(r.get("output") or "").strip())
      if m and (int(m[1]) or int(m[2])):
        notes.append(f"repaired {path}: {m[1]} file(s) moved to the top of the zip, {m[2]} replaced by a newer version")
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      notes.append(f"could not check {path}: {type(exc).__name__}: {str(exc)[:200]}")
  return notes


async def finalize(session: Any, ws: Any, deliverables: list[str], cfg: Any = None) -> list[str]:
  """Deterministic fixups before the last acceptance; returns one line per fixup. Never raises."""
  notes = await repair_zips(session, deliverables)
  workdir = posixpath.normpath(str(getattr(session, "workdir", "") or "/"))
  for path in deliverables:
    if not path.lower().endswith(".zip"):
      continue
    full = _abs(path, workdir)
    try:
      r = await session.exec(f"[ -s {sq(full)} ] && echo present", timeout_sec=30)
      if int(r.get("exit_code") or 0) == 0 and "present" in str(r.get("output") or ""):
        continue
      src = posixpath.dirname(full)
      if posixpath.normpath(src) == workdir or not src:
        src = posixpath.join(workdir, "output")
      r = await session.exec(ZIP_BUILD.format(dir=sq(src), zip=sq(full)), timeout_sec=300)
      out = str(r.get("output") or "").strip()
      if int(r.get("exit_code") or 0) == 0 and out.isdigit():
        notes.append(f"built missing {path} from {out} file(s) in {src}")
      elif int(r.get("exit_code") or 0) == 3:
        continue  # nothing to zip
      else:
        notes.append(f"could not build {path}: {out[-200:]}")
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      notes.append(f"could not build {path}: {type(exc).__name__}: {str(exc)[:200]}")
  return notes


# --- helpers ------------------------------------------------------------------------------------


def _abs(path: str, workdir: str) -> str:
  return path if path.startswith("/") else posixpath.join(workdir, path)


def _md(briefing: Any) -> str:
  fn = getattr(briefing, "markdown", None)
  try:
    return str(fn()) if callable(fn) else str(briefing)
  except Exception:  # pylint: disable=broad-except
    return str(briefing)


def _cell(text: Any, limit: int) -> str:
  text = " ".join(str(text or "").split()).replace("|", "\\|")
  return text if len(text) <= limit else text[: limit - 1] + "…"
