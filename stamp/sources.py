"""The project documents as prompt text: what the task's own files say, read once, by code.

A model on a small window spends most of a run reading the same files again: each result is cut to
`cfg.result_chars` and older results are trimmed from the history. `pack(root, workdir, instruction, budget)`
puts whole documents into the first message instead, which is cached by the server and never trimmed.

Only complete documents go in, the ones the other documents cite most first, until `budget` characters are
used. Superseded copies (`archive/` and the like), CAD/IFC/JSON files and documents that do not fit are listed
by path. Nothing here depends on a task: the order comes from the documents' own cross references.
"""

from __future__ import annotations

import dataclasses
import os
import re
from pathlib import Path

from stamp import paths, tools_docs

TEXT_EXT = {".md", ".txt", ".csv"}
PACK_EXT = TEXT_EXT | {".pdf", ".docx", ".xlsx", ".xlsm"}
SKIP_DIRS = {"tools", ".apps_data", "node_modules", "__pycache__", ".git"}
SUPERSEDED = re.compile(r"^(?:\d+[_\- ]*)?(?:archived?|superseded|obsolete|old|void(?:ed)?)$", re.I)
CHARS_PER_TOKEN = 2.8  # numeric text is 2.2, whole project documents measured 3.3
MAX_FILE_BYTES = 20 * 2**20
MAX_FILES = 200
MAX_LISTED = 40
_DOC_ID = re.compile(r"[A-Za-z0-9.\-]*\d[A-Za-z0-9.\-]*")
HEAD = ("## Source documents (complete text, already read for you)\n"
        "Work from this text; do not call read_file for these files again. It stays here for the whole task.")


@dataclasses.dataclass
class Pack:
  text: str = ""
  included: list[str] = dataclasses.field(default_factory=list)  # task-container paths
  left_out: list[str] = dataclasses.field(default_factory=list)


def tidy(text: str) -> str:
  """Drops blank lines and long runs of spaces, which cost tokens and say nothing."""
  lines = (re.sub(r"[  ]{3,}", "  ", ln.rstrip()) for ln in text.splitlines())
  return "\n".join(ln for ln in lines if ln.strip())


def _read(local: str) -> str:
  if Path(local).suffix.lower() in TEXT_EXT:
    with open(local, encoding="utf-8", errors="replace") as fh:
      return tidy(fh.read())
  return tidy(tools_docs.summarize(local))


def _doc_id(name: str) -> str:
  """The document number a file name starts with (`LAT-003_Report.pdf` -> `LAT-003`), else its stem."""
  stem = Path(name).stem
  m = _DOC_ID.match(stem)
  return m.group(0).strip(".-") if m and len(m.group(0)) >= 4 else stem


def _squash(text: str) -> str:
  return re.sub(r"\s+", "", text)


def pack(root: str, workdir: str, instruction: str, budget: int) -> Pack:
  """The documents under the mirror `root` that fit in `budget` characters, as one prompt section."""
  out, texts, listed, same = Pack(), {}, [], []
  task = _squash(instruction)
  for folder, dirs, files in os.walk(root):
    dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not paths.deny(d))
    for name in sorted(files):
      local = os.path.join(folder, name)
      rel = os.path.relpath(local, root)
      if paths.deny(rel) or Path(name).suffix.lower() not in PACK_EXT or len(texts) >= MAX_FILES:
        continue
      if any(SUPERSEDED.match(part) for part in Path(rel).parts[:-1]):
        listed.append((rel, "in a folder for superseded documents"))
        continue
      try:
        if os.path.getsize(local) > MAX_FILE_BYTES:
          listed.append((rel, "large"))
          continue
        text = _read(local)
      except Exception:  # pylint: disable=broad-except
        continue  # the tree listing still names it, and read_file reports the reason
      if len(text) > 200 and _squash(text)[:2000] in task:
        same.append(rel)
      elif text:
        texts[rel] = text

  def cited(rel: str) -> int:
    ident = _doc_id(rel)
    return (ident in instruction) + sum(ident in t for other, t in texts.items() if other != rel)

  used, parts = 0, []
  for rel in sorted(texts, key=lambda r: (-cited(r), len(texts[r]), r)):
    block = f"### {os.path.join(workdir, rel)}\n{texts[rel]}"
    if used + len(block) > budget:
      listed.append((rel, f"{len(texts[rel])} characters"))
      continue
    used += len(block)
    parts.append(block)
    out.included.append(os.path.join(workdir, rel))
  out.left_out = [os.path.join(workdir, rel) for rel, _ in listed]
  if parts:
    out.included += [os.path.join(workdir, rel) for rel in same]
    parts += [f"### {os.path.join(workdir, rel)}\n(the task instruction above, word for word)" for rel in same]
    tail = ""
    if listed:
      tail = "\n\n### Not included (use read_file or doc_find when you need one)\n" + "\n".join(
          f"- {os.path.join(workdir, rel)} ({why})" for rel, why in listed[:MAX_LISTED])
    out.text = HEAD + "\n\n" + "\n\n".join(parts) + tail
  return out


def budget_chars(cfg: object) -> int:
  """`cfg.sources_share` of the trimming threshold, at most `cfg.sources_max_tokens`, in characters (0 = off)."""
  share = float(getattr(cfg, "sources_share", 0) or 0)
  tokens = min(share * int(getattr(cfg, "compact_at_tokens", 0) or 0), int(getattr(cfg, "sources_max_tokens", 0) or 0))
  return int(max(0.0, tokens) * CHARS_PER_TOKEN)
