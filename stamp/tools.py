"""Tool registry: JSON-schema function tools and their execution (spec 3.2).

`Toolbox(session, cfg, ws=None)` exposes `schemas(role)` and
`call(name, args, deadline) -> ToolResult`. Tools run either in the task
container (`session.exec` / `read_file` / `write_file`), harness-side
(`hpython`, document summaries, image rendering) or against task MCP servers
(`taskbridge.MCPClient`). Every file tool refuses `paths.deny` paths; `bash`
is forced into `workdir`; long outputs are middle-cut and the full text spilled
to `cfg.out_dir` (`/tmp/stamp/out/<n>.txt`).

Roles: `ro` (read-only subset for the planner and verifier), `reader` (documents
only) and `rw` (everything). `mcp_read` lets the read-only roles call MCP tools
that only read.
`ledger`/`note` call `Toolbox.hooks["ledger"|"note"]` when the orchestrator
has installed them, else report "unavailable". Workspace mirror (`push`,
`pull`, `ws.local`) is a `Protocol` implemented in the recon task.
"""

from __future__ import annotations

import asyncio
import dataclasses
import difflib
import hashlib
import json
import os
import re
import signal
import sys
import time
from pathlib import Path
from typing import Any, Callable, Protocol

from stamp import paths, taskbridge, tools_docs

HARNESS_ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK_DIR = HARNESS_ROOT / "toolkit" / "playbooks"
DEFAULT_OUT_DIR = "/tmp/stamp/out"
DEFAULT_WS_ROOT = os.path.join(os.path.expanduser("~"), "ws")  # [rev] $HOME/ws
DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600
DEADLINE_MARGIN = 30  # seconds kept back from any tool timeout
OUTPUT_BYTES = 8 * 1024**2
STRUCTURED_BYTES = 50 * 1024**2
MCP_TOP = 10
RO_TOOLS = ("read_file", "view_image", "hpython", "pull", "mcp_find", "mcp_read", "doc_find", "doc_neighbors", "playbook",
            "clause_find", "ledger", "note")
RW_ONLY = ("bash", "python", "write_file", "edit_file", "push", "mcp_call")
READER_TOOLS = ("read_file", "view_image", "hpython", "doc_find", "doc_neighbors")  # role "reader": `read_docs` sub-agents
MUTATING = frozenset({"bash", "python", "write_file", "edit_file", "push", "mcp_call"})  # may change container files
# Verbs in MCP tool names. A tool with neither an annotation nor one of these is treated as neither read nor write.
MCP_WRITE_VERBS = frozenset("""add append apply approve archive assign cancel close complete copy create delete draft edit
  execute export fill format import insert merge modify move post publish put remove rename replace reply run save schedule
  send set submit update upload write""".split())
MCP_READ_VERBS = frozenset("""check count describe download fetch find get inspect list lookup open preview query read
  search show summarize view""".split())
_WORD = re.compile(r"[a-z0-9]+")


class Workspace(Protocol):
  """Harness-side mirror of the task's input tree (implemented in recon)."""

  def local(self, path: str) -> str | None:
    """Local mirror path for a task-container `path`, or None when absent."""

  async def push(self, path: str) -> str:
    """Copies mirror -> task container; returns a status line."""

  async def pull(self, path: str) -> str:
    """Copies task container -> mirror; returns a status line."""


@dataclasses.dataclass
class ToolResult:
  text: str
  images: list[bytes] = dataclasses.field(default_factory=list)


def middle_cut(text: str, limit: int, note: str = "") -> str:
  """Keeps the head and tail of `text` within `limit` chars."""
  if len(text) <= limit:
    return text
  half = max(0, (limit - 200) // 2)
  cut = len(text) - 2 * half
  marker = f"\n... [{cut} chars cut{note}] ...\n"
  return text[:half] + marker + text[-half:] if half else marker


def sq(text: str) -> str:
  """Always single-quotes `text` for a POSIX shell (`shlex.quote` skips safe words)."""
  return "'" + str(text).replace("'", "'\\''") + "'"


def _s(name: str, description: str, props: dict[str, Any], required: list[str]) -> dict[str, Any]:
  return {
      "type": "function",
      "function": {
          "name": name,
          "description": description,
          "parameters": {"type": "object", "properties": props, "required": required},
      },
  }


_STR = {"type": "string"}
_INT = {"type": "integer"}
_TIMEOUT = {"type": "integer", "description": f"seconds, default {DEFAULT_TIMEOUT}, max {MAX_TIMEOUT}"}


class Toolbox:
  """Executes the harness tools for one task session."""

  def __init__(self, session: Any, cfg: Any, ws: Workspace | None = None):
    self.session, self.cfg, self.ws = session, cfg, ws
    self.hooks: dict[str, Callable[..., str]] = dict(getattr(cfg, "hooks", None) or {})
    self.out_dir = str(getattr(cfg, "out_dir", "") or DEFAULT_OUT_DIR)
    self.ws_root = str(getattr(cfg, "ws_root", "") or DEFAULT_WS_ROOT)
    self._spill_n = 0
    self.mcp_writes = 0  # MCP calls that may have changed app state (world-mode acceptance, A7)
    self._epoch = 0  # bumped by every tool that may change container files (mirror freshness)
    self._fresh: dict[str, tuple[int, str]] = {}  # path -> (epoch, mirror state) from `_mirror_state`
    self._catalog: list[dict[str, Any]] | None = None
    self._clients: dict[str, Any] = {}
    self.publish: list[str] | None = None  # set while the builder runs: files hpython writes are copied to the task
    self.in_prompt: set[str] = set()  # files whose complete text is in every role's first message (`stamp.sources`)
    self.docgraph: Any = None  # `stamp.docgraph.DocGraph`; loaded lazily from <out_dir>/docgraph.json
    self._handlers: dict[str, Callable[..., Any]] = {
        "bash": self.bash, "python": self.python, "hpython": self.hpython,
        "read_file": self.read_file, "write_file": self.write_file, "edit_file": self.edit_file,
        "view_image": self.view_image, "push": self.push, "pull": self.pull,
        "mcp_find": self.mcp_find, "mcp_call": self.mcp_call, "playbook": self.playbook,
        "clause_find": self.clause_find, "doc_find": self.doc_find, "doc_neighbors": self.doc_neighbors,
        "ledger": self.ledger, "note": self.note, "mcp_read": self.mcp_read, "read_docs": self.read_docs,
    }

  # --- registry -----------------------------------------------------------------

  def schemas(self, role: str | set[str]) -> list[dict[str, Any]]:
    """Function-tool schemas for `role` (`"ro"` or `"rw"`, or a set of roles)."""
    roles = {role} if isinstance(role, str) else set(role)
    rw = "rw" in roles
    names = list(READER_TOOLS) if "reader" in roles else list(RO_TOOLS) + (list(RW_ONLY) if rw else [])
    if not getattr(self.session, "mcp_servers", None):
      names = [n for n in names if not n.startswith("mcp_")]
    if getattr(self.cfg, "readers", False) and "reader" not in roles:
      names.append("read_docs")
    order = ["bash", "python", "hpython", "read_file", "write_file", "edit_file", "view_image",
             "push", "pull", "mcp_find", "mcp_read", "mcp_call", "doc_find", "doc_neighbors", "read_docs", "playbook",
             "clause_find", "ledger", "note"]
    all_schemas = self._schemas(readonly=not rw)
    return [all_schemas[n] for n in order if n in names]

  def _schemas(self, readonly: bool) -> dict[str, dict[str, Any]]:
    hp_note = (
        " This role is read-only: do not write files from hpython; compute and report."
        if readonly else " Files you write under the task's paths are copied to the task container for you."
    )
    return {
        "bash": _s("bash", "Run a shell command in the task container (cwd = workdir). Long output is "
                   "middle-cut and spilled to a file.", {"command": _STR, "timeout_sec": _TIMEOUT}, ["command"]),
        "python": _s("python", "Run Python 3 code in the task container (its own packages; injected toolkit "
                     "on PYTHONPATH when available).", {"code": _STR, "timeout_sec": _TIMEOUT}, ["code"]),
        "hpython": _s("hpython", "Run Python harness-side with the full engineering stack (numpy, scipy, "
                      "pandas, pymupdf, ezdxf, ifcopenshell, PyNite, fluids, CoolProp, toolkit.engcalc) in the "
                      "mirror of the task folder; the task's absolute paths work here too. Preferred for calculations and "
                      "PDF/DXF/IFC work." + hp_note,
                      {"code": _STR, "timeout_sec": _TIMEOUT}, ["code"]),
        "read_file": _s("read_file", "Read a text file with line numbers (optional 1-based line range). "
                        "PDF/XLSX/DOCX/DXF/IFC files are summarised structurally.",
                        {"path": _STR, "start_line": _INT, "end_line": _INT}, ["path"]),
        "write_file": _s("write_file", "Create or overwrite (or append to) a file in the task container; "
                         "parent directories are created.",
                         {"path": _STR, "content": _STR, "append": {"type": "boolean"}}, ["path", "content"]),
        "edit_file": _s("edit_file", "Exact-match replace `old` with `new` in a file (old must occur once "
                        "unless replace_all).",
                        {"path": _STR, "old": _STR, "new": _STR, "replace_all": {"type": "boolean"}},
                        ["path", "old", "new"]),
        "view_image": _s("view_image", "Look at a PDF page or image (rendered to <=1568 px). zoom_box = "
                         "[x0,y0,x1,y1] fractions crops for detail.",
                         {"path": _STR, "page": {"type": "integer", "description": "1-based PDF page"},
                          "zoom_box": {"type": "array", "items": {"type": "number"}}}, ["path"]),
        "push": _s("push", "Copy a file from the workspace mirror into the task container (deliverables "
                   "must be pushed).", {"path": _STR}, ["path"]),
        "pull": _s("pull", "Copy a file from the task container into the workspace mirror.",
                   {"path": _STR}, ["path"]),
        "mcp_find": _s("mcp_find", "Search the task's MCP tool catalog; returns the best matches with "
                       "their input schemas.", {"query": _STR}, ["query"]),
        "mcp_call": _s("mcp_call", "Call an MCP tool (server and tool names from mcp_find).",
                       {"server": _STR, "tool": _STR, "arguments": {"type": "object"}}, ["server", "tool"]),
        "mcp_read": _s("mcp_read", "Call an MCP tool that only reads (list, get, search, open...); several can run in "
                       "one reply. Tools that change anything are refused.",
                       {"server": _STR, "tool": _STR, "arguments": {"type": "object"}}, ["server", "tool"]),
        "read_docs": _s("read_docs", "Send up to 4 independent reading questions to parallel read-only assistants and get "
                        "short cited findings back, so long documents stay out of your context. For locating and extracting "
                        "facts only; read a governing clause or value yourself before relying on it.",
                        {"tasks": {"type": "array", "maxItems": 4, "items": {"type": "object", "properties": {
                            "question": {"type": "string", "description": "one self-contained question, with the units or "
                                         "format wanted"},
                            "paths": {"type": "array", "items": _STR, "description": "files to read"}},
                            "required": ["question", "paths"]}}}, ["tasks"]),
        "doc_find": _s("doc_find", "Search the document graph built over the input set (sheet refs such as "
                       "S-201 or detail 3/A-501, code clauses such as ASCE 7 \u00a712.8 or NEC 310.16, grid labels, "
                       "equipment tags such as AHU-1, headings, words). Returns file, page, bbox and snippet per hit "
                       "plus a ready-to-call view_image(..., zoom_box=...) line.", {"query": _STR}, ["query"]),
        "doc_neighbors": _s("doc_neighbors", "Follow references in the document graph from one node: what "
                            "cites a clause or sheet (direction 'in'), what a page or sheet points to ('out'), or "
                            "both. node = an id from doc_find (e.g. 'spec:NEC §310.16') or a reference such as "
                            "S-201, NEC 310.16, AHU-1. depth 1-3 (2 = e.g. sheet -> its page -> refs on it); "
                            "kind filters results (callout, page, sheet, spec-section, tag, grid, table, file). "
                            "Also prints the node as a ready ledger source{file,page,clause}.",
                            {"node": _STR, "depth": _INT,
                             "direction": {"type": "string", "enum": ["in", "out", "both"]}, "kind": _STR},
                            ["node"]),
        "playbook": _s("playbook", "Read an engineering playbook by name; empty name lists the index.",
                       {"name": _STR}, []),
        "clause_find": _s("clause_find", "Find code clauses by topic or clause id (e.g. 'diaphragm shear', "
                          "'NEC 310.16'); returns `clause | functions | playbooks` so you can cite the "
                          "clause, call the engcalc function and read the playbook.",
                          {"topic": _STR}, ["topic"]),
        "ledger": _s("ledger", "Add or update a constraint row. action: add|update|list; status: "
                     "open|met|violated|n/a; evidence: how it was checked (needed to mark a hard row met). After "
                     "planning, what a hard row demands changes only with a `reason` citing the source.",
                     {"action": _STR, "id": _STR, "requirement": _STR, "text": _STR,
                      "kind": {"type": "string", "enum": ["numeric", "presence", "clause", "scope"]},
                      "hard": {"type": "boolean"}, "required": _STR, "provided": _STR, "unit": _STR,
                      "source": {"type": "object", "properties": {"file": _STR, "page": _STR, "clause": _STR}},
                      "check": {"type": "object", "properties": {
                          "mode": {"type": "string", "enum": ["python", "manual", "n/a"]}, "code": _STR}},
                      "check_code": _STR, "status": _STR, "evidence": _STR, "deliverable": _STR, "reason": _STR},
                     ["action"]),
        "note": _s("note", "Save a durable note that survives context compaction.", {"text": _STR}, ["text"]),
    }

  async def call(self, name: str, args: Any, deadline: float) -> ToolResult:
    """Runs tool `name`; never raises for bad input (returns `error: ...`)."""
    handler = self._handlers.get(name)
    if handler is None:
      return ToolResult(f"error: unknown tool {name!r}")
    if isinstance(args, str):
      args = _parse_args(args)
      if not isinstance(args, dict):
        return ToolResult(f"error: arguments are not a JSON object: {str(args)[:200]}")
    if not isinstance(args, dict):
      return ToolResult("error: arguments must be a JSON object")
    try:
      try:
        return await handler(**args, _deadline=deadline)
      finally:
        if name in MUTATING:
          self._epoch += 1
    except TypeError as exc:
      return ToolResult(f"error: bad arguments for {name}: {exc}")
    except (taskbridge.Cancelled, asyncio.CancelledError):
      raise
    except Exception as exc:  # pylint: disable=broad-except
      hint = ""
      if name in ("read_file", "view_image") and "no such file" in str(exc).lower():
        hint = await asyncio.to_thread(self._similar, str(args.get("path") or ""))
      return ToolResult(f"error: {type(exc).__name__}: {str(exc)[:1000]}{hint}")

  def _similar(self, path: str) -> str:
    """Paths of mirrored files whose name resembles `path`'s, for a wrong guess."""
    if self.ws is None or not getattr(self.ws, "mirrored", False):
      return ""
    names: dict[str, list[str]] = {}
    for folder, _, files in os.walk(self.ws.root):
      for f in files:
        names.setdefault(f.lower(), []).append(os.path.relpath(os.path.join(folder, f), self.ws.root))
      if len(names) > 5000:
        break
    wanted = os.path.basename(path.rstrip("/")).lower()
    close = [wanted] if wanted in names else difflib.get_close_matches(wanted, names, n=3, cutoff=0.6)
    found = [os.path.join(self.ws.workdir, rel) for c in close for rel in names[c]][:4]
    return ". Did you mean: " + ", ".join(found) if found else ""

  # --- helpers ------------------------------------------------------------------

  def _timeout(self, timeout_sec: Any, deadline: float) -> int:
    asked = int(timeout_sec or DEFAULT_TIMEOUT)
    left = int(deadline - time.monotonic() - DEADLINE_MARGIN)
    return max(1, min(asked, MAX_TIMEOUT, max(left, 1)))

  def _truncate(self, text: str, hint: str = "") -> str:
    limit = int(getattr(self.cfg, "result_chars", 20000) or 20000)
    if len(text) <= limit:
      return text
    os.makedirs(self.out_dir, exist_ok=True)
    self._spill_n += 1
    spill = os.path.join(self.out_dir, f"{self._spill_n}.txt")
    with open(spill, "w", encoding="utf-8", errors="replace") as fh:
      fh.write(text[:OUTPUT_BYTES // 4])
    return middle_cut(text, limit, f"{hint}; full output: {spill} (harness-side; read with hpython)")

  def _path(self, path: Any) -> str:
    full = paths.resolve(str(path), self.session.workdir)
    if paths.deny(full):
      raise PermissionError(f"path denied by policy: {full}")
    return full

  def _writable(self, path: Any) -> str:
    full = self._path(path)
    if not paths.allowed_write(full, self.session.workdir, os.environ.get("HOME", "/root")):
      raise PermissionError(f"writes are limited to the workdir, $HOME and /tmp: {full}")
    return full

  async def _local_copy(self, full: str) -> tuple[str, bool, str]:
    """`(local path, delete it afterwards, note)` holding what the task container has at `full`.

    The mirror copy is used only while it matches the container; when they differ the container wins
    and the note says so (the mirror may hold unpushed work, so it is never overwritten here).
    """
    local = self.ws.local(full) if self.ws is not None else None
    if local and os.path.exists(local):
      state = await self._mirror_state(full, local)
      if state == "same":
        return local, False, ""
      if state == "missing":
        return local, False, "[mirror copy: this file is not in the task container yet; `push` it]\n"
      try:
        data = await self.session.read_file(full)
      except taskbridge.TaskError:  # over the 10 MB read limit
        return local, False, "[mirror copy: the task container has a different version; `pull` it first]\n"
      return (tools_docs.temp_copy(data, Path(full).suffix.lower()), True,
              "[task-container version; the mirror copy differs: `push` to publish yours or `pull` to refresh it]\n")
    data = await self.session.read_file(full)
    return tools_docs.temp_copy(data, Path(full).suffix.lower()), True, ""

  async def _mirror_state(self, full: str, local: str) -> str:
    """"same", "differs" or "missing" (no container file); "same" when the probe gives no answer."""
    stat = os.stat(local)
    key = f"{full}|{stat.st_mtime_ns}|{stat.st_size}"
    known = self._fresh.get(key)
    if known is not None and known[0] == self._epoch:
      return known[1]
    epoch = self._epoch
    result = await self.session.exec(f"if [ -f {sq(full)} ]; then sha256sum {sq(full)}; else echo STAMP_ABSENT; fi", timeout_sec=60)
    out = str(result.get("output") or "")
    remote = re.search(r"\b[0-9a-f]{64}\b", out)
    if remote:
      state = "same" if remote.group(0) == await asyncio.to_thread(_sha256, local) else "differs"
    else:
      state = "missing" if "STAMP_ABSENT" in out else "same"
    self._fresh[key] = (epoch, state)
    return state

  @staticmethod
  def _exec_text(result: dict[str, Any]) -> str:
    text = str(result.get("output") or "")
    tail = []
    if result.get("timed_out"):
      tail.append("[timed out]")
    if result.get("truncated"):
      tail.append("[output truncated by the evaluator]")
    if result.get("exit_code") not in (0, None):
      tail.append(f"[exit code {result.get('exit_code')}]")
    return (text.rstrip("\n") + ("\n" + " ".join(tail) if tail else "")) or "(no output)"

  # --- execution tools ------------------------------------------------------------

  def _bin_env(self) -> str:
    """`export` prefix putting the injected `<site>/bin` (sculta) on PATH; "" without a site."""
    site = str(getattr(self.cfg, "site_dir", "") or "")
    return f"export PATH={site}/bin:$PATH SCULTA_BIN={site}/bin/sculta; " if site else ""

  async def bash(self, command: str, timeout_sec: int | None = None, *, _deadline: float) -> ToolResult:
    wrapped = f"cd {sq(self.session.workdir)} || exit 1; {self._bin_env()}{command}"
    result = await self.session.exec(wrapped, timeout_sec=self._timeout(timeout_sec, _deadline))
    return ToolResult(self._truncate(self._exec_text(result)) + self._no_module(result))

  def _no_module(self, result: dict[str, Any]) -> str:
    """Where to run a script that lacks a package here; without it a model tries pip, which has no network."""
    m = re.search(r"No module named '([\w.]+)'", str(result.get("output") or "")) if result.get("exit_code") else None
    if not m:
      return ""
    return (f"\n[harness] The task container has no {m.group(1)} and pip has no network. Run this code with `hpython` instead: it "
            "has the full engineering stack" + (", and the task's paths work there." if self._synced() else "."))

  async def python(self, code: str, timeout_sec: int | None = None, *, _deadline: float) -> ToolResult:
    site = str(getattr(self.cfg, "site_dir", "") or "")
    env = f"PYTHONPATH={site}${{PYTHONPATH:+:$PYTHONPATH}} " if site else ""
    cmd = f"cd {sq(self.session.workdir)} || exit 1; {self._bin_env()}{env}python3 -c {sq(code)}"
    result = await self.session.exec(cmd, timeout_sec=self._timeout(timeout_sec, _deadline))
    return ToolResult(self._truncate(self._exec_text(result)) + self._no_module(result))

  async def hpython(self, code: str, timeout_sec: int | None = None, *, _deadline: float) -> ToolResult:
    os.makedirs(self.ws_root, exist_ok=True)
    code, mapped = await self._map_paths(str(code))
    before = self._mirror_files() if self.publish is not None else {}
    env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR") if key in os.environ}
    env.update(PYTHONPATH=str(HARNESS_ROOT), MPLBACKEND="Agg")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-c", code, cwd=self.ws_root, env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True,
    )
    timeout = self._timeout(timeout_sec, _deadline)
    out = bytearray()
    timed_out, truncated = False, False
    try:
      async with asyncio.timeout(timeout):
        while chunk := await proc.stdout.read(65536):
          remaining = OUTPUT_BYTES - len(out)
          out.extend(chunk[:remaining])
          if len(chunk) > remaining:
            truncated = True
            break
        if not truncated:
          await proc.wait()
    except TimeoutError:
      timed_out = True
    finally:
      if timed_out or truncated or proc.returncode is None:
        try:
          os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
          pass
        # Drain the pipe so asyncio's subprocess transport can finish closing.
        while await proc.stdout.read(65536):
          pass
        await proc.wait()
    text = self._exec_text({
        "output": out.decode("utf-8", "replace"), "exit_code": proc.returncode, "timed_out": timed_out,
        "truncated": truncated,
    })
    if timed_out:
      text += f" (after {timeout}s)"
    if mapped:
      text = text.replace(self.ws.root, self.ws.workdir)
    if self.publish is not None:
      text += await self._publish(before, mapped)
    return ToolResult(self._truncate(text))

  def _synced(self) -> bool:
    """True when the mirror stands for a whole task folder that has a path of its own."""
    return bool(getattr(self.ws, "mirrored", False)) and str(getattr(self.ws, "workdir", "/")) != "/"

  async def _map_paths(self, code: str) -> tuple[str, bool]:
    """`code` with the task's absolute paths pointing into the mirror, where hpython runs, and whether any did.

    The task folder does not exist on the harness side, so a script with the paths of the instruction failed there.
    Named files that the task container has in another version are pulled first.
    """
    if not self._synced():
      return code, False
    path = re.compile(rf"(?<![\w./\-]){re.escape(self.ws.workdir)}(?![\w.\-])((?:/[\w.\-+@()]+)*)")
    names = {m.group(0) for m in path.finditer(code)}
    for full in sorted(n for n in names if Path(n).suffix)[:20]:
      local = self.ws.local(full)
      if local and (not os.path.exists(local) or await self._mirror_state(full, local) == "differs"):
        await self.ws.pull(full)  # an error means it exists on neither side: the script is about to write it
    return path.sub(lambda m: self.ws.root + m.group(1), code), bool(names)

  def _mirror_files(self) -> dict[str, tuple[int, int]]:
    if not self._synced():
      return {}
    out: dict[str, tuple[int, int]] = {}
    for folder, dirs, files in os.walk(self.ws.root):
      dirs[:] = [d for d in dirs if d not in ("__pycache__", "_stamp_verify")]
      for name in files:
        try:
          st = os.stat(os.path.join(folder, name))
        except OSError:
          continue
        out[os.path.relpath(os.path.join(folder, name), self.ws.root)] = (st.st_mtime_ns, st.st_size)
    return out

  async def _publish(self, before: dict[str, tuple[int, int]], mapped: bool) -> str:
    """Copies what the script wrote to the task container; returns the line that says so.

    Everything when the script used the task's paths, else only files in a deliverable's folder.
    """
    if not self._synced():
      return ""
    after = self._mirror_files()
    changed = [os.path.join(self.ws.workdir, rel) for rel in sorted(after) if before.get(rel) != after[rel]]
    folders = [os.path.dirname(os.path.normpath(os.path.join(self.ws.workdir, d))) + "/" for d in self.publish or []]
    lines = []
    for full in [p for p in changed if mapped or any(p.startswith(f) for f in folders)][:40]:
      note = await self.ws.push(full)
      lines.append(full if note.startswith("pushed") else note)
    self._epoch += bool(lines)
    return "\n[copied to the task container: " + "; ".join(lines) + "]" if lines else ""

  # --- file tools -----------------------------------------------------------------

  async def read_file(self, path: str, start_line: int | None = None, end_line: int | None = None,
                      *, _deadline: float) -> ToolResult:
    full = self._path(path)
    if full in self.in_prompt and not (start_line or end_line) and not getattr(self.cfg, "readers", False):
      local = self.ws.local(full) if self.ws is not None else None
      if local and os.path.exists(local) and await self._mirror_state(full, local) == "same":
        return ToolResult(f"{full} is already complete in your first message (the instruction or \"Source documents\"). Use that text.")
    if tools_docs.is_structured(full):
      text = await self._structured(full)
    else:
      try:
        text = (await self.session.read_file(full)).decode("utf-8", "replace")
      except Exception as exc:  # pylint: disable=broad-except
        if "is a directory" not in str(exc).lower():
          raise
        listed = await self.session.exec(f"ls -p {sq(full)}", timeout_sec=30)
        return ToolResult(self._truncate(f"{full} is a folder; it holds:\n{self._exec_text(listed)}"))
    lines = text.splitlines()
    lo = max(1, int(start_line or 1))
    hi = min(len(lines), int(end_line or len(lines)))
    body = "\n".join(f"{n}: {lines[n - 1]}" for n in range(lo, hi + 1))
    head = f"{full} ({len(lines)} lines" + (f", showing {lo}-{hi}" if (lo, hi) != (1, len(lines)) else "") + ")\n"
    limit = int(getattr(self.cfg, "result_chars", 20000) or 20000)
    if len(head) + len(body) > limit:  # whole lines from the start, so that nothing is lost in the middle
      shown = body[:max(0, limit - len(head) - 200)].rpartition("\n")[0]
      if shown:
        last = lo + shown.count("\n")
        return ToolResult(f"{head}{shown}\n[cut: this is only lines {lo}-{last} of {len(lines)}. Read on with start_line={last + 1}]")
    return ToolResult(self._truncate(head + body))

  async def _structured(self, full: str) -> str:
    local, temp, note = await self._local_copy(full)
    try:
      if os.path.getsize(local) > STRUCTURED_BYTES:
        return "[file exceeds the structured read limit; use hpython to inspect selected records]"
      return note + tools_docs.summarize(local)
    except Exception as exc:  # pylint: disable=broad-except
      with open(local, "rb") as fh:
        raw = fh.read(min(OUTPUT_BYTES, 2 * self.cfg.result_chars))
      return f"[structural summary failed: {type(exc).__name__}: {exc}; raw text follows]\n" + raw.decode(
          "utf-8", "replace")
    finally:
      if temp:
        os.unlink(local)

  async def write_file(self, path: str, content: str, append: bool = False, *, _deadline: float) -> ToolResult:
    full = self._writable(path)
    size = await self.session.write_file(full, content, append=bool(append))
    return ToolResult(f"{'appended to' if append else 'wrote'} {full} ({size} bytes)")

  async def edit_file(self, path: str, old: str, new: str, replace_all: bool = False,
                      *, _deadline: float) -> ToolResult:
    full = self._writable(path)
    if not old:
      return ToolResult("error: `old` must not be empty")
    text = (await self.session.read_file(full)).decode("utf-8", "replace")
    n = text.count(old)
    if n == 0:
      return ToolResult(f"error: `old` not found in {full}")
    if n > 1 and not replace_all:
      return ToolResult(f"error: `old` occurs {n} times in {full}; pass replace_all or be more specific")
    text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    await self.session.write_file(full, text)
    done = n if replace_all else 1
    return ToolResult(f"{full}: {done} replacement{'s' if done != 1 else ''}")

  async def view_image(self, path: str, page: int = 1, zoom_box: Any = None, *, _deadline: float) -> ToolResult:
    full = self._path(path)
    ext = Path(full).suffix.lower()
    if ext != ".pdf" and ext not in tools_docs.IMAGE_EXT:
      return ToolResult(f"error: view_image handles .pdf and raster images, not {ext or 'this file'}")
    local, temp, note = await self._local_copy(full)
    try:
      if not getattr(self.cfg, "vision_ok", True):
        text = "vision unavailable (the model endpoint rejects images)"
        if ext == ".pdf":
          text += "; page text follows:\n" + tools_docs.pdf_pages_text(local, [int(page or 1)])
        return ToolResult(self._truncate(text))
      png = tools_docs.render(local, int(page or 1), zoom_box)
      where = f"{full}" + (f" page {page}" if ext == ".pdf" else "") + (f" zoom {list(zoom_box)}" if zoom_box else "")
      return ToolResult(f"{note}image of {where} ({len(png)} bytes PNG)", [png])
    finally:
      if temp:
        os.unlink(local)

  async def push(self, path: str, *, _deadline: float) -> ToolResult:
    if self.ws is None:
      return ToolResult("push unavailable: no workspace mirror for this task")
    return ToolResult(await self.ws.push(self._writable(path)))

  async def pull(self, path: str, *, _deadline: float) -> ToolResult:
    if self.ws is None:
      return ToolResult("pull unavailable: no workspace mirror for this task")
    return ToolResult(await self.ws.pull(self._path(path)))

  # --- MCP ------------------------------------------------------------------------

  async def _client(self, server: dict[str, Any]) -> Any:
    name = str(server.get("name") or server.get("url") or "")
    if name not in self._clients:
      client = taskbridge.MCPClient(self.session, str(server.get("url") or ""))
      try:
        await client.initialize()
      except Exception as exc:  # pylint: disable=broad-except
        await self.session.log(f"mcp {name}: initialize failed: {str(exc)[:200]}")
      self._clients[name] = client
    return self._clients[name]

  async def catalog(self) -> list[dict[str, Any]]:
    """All MCP tools across the task's servers (cached after the first call)."""
    if self._catalog is None:
      found = []
      for server in getattr(self.session, "mcp_servers", None) or []:
        name = str(server.get("name") or server.get("url") or "")
        try:
          client = await self._client(server)
          for tool in await client.list_tools():
            found.append({**tool, "server": name})
        except Exception as exc:  # pylint: disable=broad-except
          await self.session.log(f"mcp {name}: list_tools failed: {str(exc)[:200]}")
      self._catalog = found
    return self._catalog

  async def mcp_find(self, query: str, *, _deadline: float) -> ToolResult:
    catalog = await self.catalog()
    if not catalog:
      return ToolResult("no MCP tools are available for this task")
    q = set(_WORD.findall(str(query).lower()))
    scored = []
    for tool in catalog:
      text = f"{tool['name']} {tool.get('description', '')}".lower()
      words = set(_WORD.findall(text))
      score = len(q & words) + sum(0.5 for w in q if len(w) > 3 and w in text)
      scored.append((score, tool))
    scored.sort(key=lambda s: (-s[0], s[1]["name"]))
    lines = [f"{len(catalog)} MCP tools; best matches for {query!r}:"]
    for score, tool in scored[:MCP_TOP]:
      desc = middle_cut(tool.get("description", "").strip(), 300)
      lines.append(f"{tool['server']}/{tool['name']} — {desc}")
      lines.append(f"  input: {_schema_summary(tool.get('inputSchema') or {})}")
    return ToolResult(self._truncate("\n".join(lines)))

  async def mcp_call(self, server: str, tool: str, arguments: dict[str, Any] | None = None,
                     *, _deadline: float) -> ToolResult:
    match = next((s for s in getattr(self.session, "mcp_servers", None) or []
                  if str(s.get("name") or s.get("url") or "") == server), None)
    if match is None:
      return ToolResult(f"error: unknown MCP server {server!r}; use mcp_find")
    client = await self._client(match)
    result = await client.call_tool(tool, dict(arguments or {}))
    content = result.get("content") if isinstance(result, dict) else None
    if isinstance(content, list):
      texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
      body = "\n".join(texts) if texts else json.dumps(content, default=str)
    else:
      body = json.dumps(result, default=str)
    if isinstance(result, dict) and result.get("isError"):
      body = "error: MCP tool reported an error:\n" + body
    elif await self._mcp_effect(server, tool) == "write":
      self.mcp_writes += 1
    return ToolResult(self._truncate(body))

  async def mcp_read(self, server: str, tool: str, arguments: dict[str, Any] | None = None,
                     *, _deadline: float) -> ToolResult:
    if await self._mcp_effect(server, tool) != "read":
      return ToolResult(f"error: {tool} is not known to be read-only; mcp_read only calls tools that read")
    return await self.mcp_call(server, tool, arguments, _deadline=_deadline)

  async def _mcp_effect(self, server: str, tool: str) -> str:
    """"read", "write" or "unknown", from the tool's `readOnlyHint` annotation, else the verbs in its name."""
    entry = next((t for t in self._catalog or [] if t.get("name") == tool and t.get("server") == server), {})
    hints = entry.get("annotations") if isinstance(entry.get("annotations"), dict) else {}
    if isinstance(hints.get("readOnlyHint"), bool):
      return "read" if hints["readOnlyHint"] else "write"
    words = set(_WORD.findall(re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(tool)).lower()))
    if words & MCP_WRITE_VERBS:
      return "write"
    return "read" if words & MCP_READ_VERBS else "unknown"

  async def read_docs(self, tasks: list[dict[str, Any]], *, _deadline: float) -> ToolResult:
    hook = self.hooks.get("read_docs")
    if hook is None:
      return ToolResult("read_docs unavailable in this phase; use read_file")
    if not isinstance(tasks, list) or not tasks or not all(isinstance(t, dict) and t.get("question") for t in tasks):
      return ToolResult("error: tasks must be a list of {question, paths}")
    return ToolResult(self._truncate(await hook(tasks[:4], _deadline)))

  # --- playbook / hooks -----------------------------------------------------------

  async def playbook(self, name: str = "", *, _deadline: float) -> ToolResult:
    name = (name or "").strip()
    if not name:
      target = PLAYBOOK_DIR / "INDEX.md"
    elif not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
      return ToolResult(f"error: playbook names are lowercase words joined by '-', not {name!r}")
    else:
      target = PLAYBOOK_DIR / f"{name}.md"
    if not target.is_file():
      return ToolResult(f"error: no playbook {name or 'INDEX'!r}; call playbook with an empty name for the list")
    return ToolResult(self._truncate(target.read_text(encoding="utf-8")))

  async def clause_find(self, topic: str, *, _deadline: float) -> ToolResult:
    from toolkit.engcalc import clauses  # harness-side only; keeps import cost off other tools

    topic = str(topic or "").strip()
    if not topic:
      return ToolResult("error: clause_find needs a topic or clause id, e.g. 'diaphragm shear' or 'NEC 310.16'")
    hits = clauses.find(topic, k=8)
    if not hits:
      return ToolResult(f"no clauses match {topic!r}; try other words or a standard name (e.g. 'ASCE 7')")
    lines = ["clause | functions | playbooks"]
    for h in hits:
      lines.append(f"{h['clause_id']} ({h['topic'][:80]}) | {', '.join(h['functions']) or '-'} | "
                   f"{', '.join(h['playbooks']) or '-'}")
    return ToolResult(self._truncate("\n".join(lines)))

  async def doc_find(self, query: str, *, _deadline: float) -> ToolResult:
    graph = self._docgraph()
    if graph is None:
      return ToolResult("no document graph for this task (input set not mirrored or STAMP_DOCGRAPH off); "
                        "use read_file / view_image directly")
    from stamp import docgraph  # pylint: disable=import-outside-toplevel

    hits = graph.find(str(query or ""), k=10)
    return ToolResult(self._truncate(docgraph.format_hits(hits)))

  async def doc_neighbors(self, node: str, depth: int = 1, direction: str = "both", kind: str = "", *,
                          _deadline: float) -> ToolResult:
    graph = self._docgraph()
    if graph is None:
      return ToolResult("no document graph for this task (input set not mirrored or STAMP_DOCGRAPH off); "
                        "use read_file / view_image directly")
    from stamp import docgraph  # pylint: disable=import-outside-toplevel

    if direction not in ("in", "out", "both"):
      return ToolResult(f"error: direction must be in, out or both, not {direction!r}")
    start = graph.resolve(str(node or ""))
    if start is None:
      return ToolResult(f"no node matches {node!r}; try doc_find first")
    try:
      depth = int(depth or 1)
    except (TypeError, ValueError):
      return ToolResult(f"error: depth must be an integer 1-{docgraph.MAX_DEPTH}")
    kinds = {k.strip() for k in str(kind or "").split(",") if k.strip()} or None
    steps = graph.neighbors(start, depth=depth, kinds=kinds, direction=direction)
    return ToolResult(self._truncate(docgraph.format_neighbors(graph, start, steps)))

  def _docgraph(self) -> Any:
    if not getattr(self.cfg, "docgraph", True):
      return None
    if self.docgraph is None:
      path = os.path.join(self.out_dir, "docgraph.json")
      if os.path.isfile(path):
        from stamp import docgraph  # pylint: disable=import-outside-toplevel

        self.docgraph = docgraph.DocGraph.load(path)
    return self.docgraph

  async def ledger(self, *, _deadline: float, **row: Any) -> ToolResult:
    hook = self.hooks.get("ledger")
    if hook is None:
      return ToolResult("ledger unavailable in this phase")
    return ToolResult(str(hook(row)))

  async def note(self, text: str, *, _deadline: float) -> ToolResult:
    hook = self.hooks.get("note")
    if hook is None:
      return ToolResult("note unavailable in this phase")
    return ToolResult(str(hook(str(text))))


def _sha256(path: str) -> str:
  with open(path, "rb") as fh:
    return hashlib.file_digest(fh, "sha256").hexdigest()


def _parse_args(raw: str) -> Any:
  try:
    return json.loads(raw or "{}")
  except ValueError:
    return raw


def _schema_summary(schema: dict[str, Any]) -> str:
  props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
  required = set(schema.get("required") or [])
  if not props:
    return "{}"
  parts = []
  for key, spec in list(props.items())[:12]:
    kind = spec.get("type", "any") if isinstance(spec, dict) else "any"
    parts.append(f"{key}{'*' if key in required else ''}: {kind}")
  more = f", +{len(props) - 12} more" if len(props) > 12 else ""
  return "{" + ", ".join(parts) + more + "}"
