"""Path policy for the file tools: fair-play deny-list and write scope.

Spec section 5: the harness never reads `tests/`, `reference/`,
`ground_truth*`, `grader*` or `.plebench` paths. Every file tool calls
`deny()` before touching the task container or the mirror.
"""

from __future__ import annotations

import posixpath

DENY_EXACT = frozenset({"tests", "reference", ".plebench"})
DENY_PREFIXES = ("ground_truth", "grader")


def deny(path: str) -> bool:
  """True when any segment of `path` is on the deny-list (case-insensitive).

  Args:
    path: Absolute or relative POSIX path.

  Returns:
    Whether the path must be refused.
  """
  for segment in str(path).replace("\\", "/").split("/"):
    s = segment.strip().lower()
    if s in DENY_EXACT or s.startswith(DENY_PREFIXES):
      return True
  return False


def resolve(path: str, workdir: str) -> str:
  """Absolute, normalised form of `path`; relative paths are under `workdir`."""
  path = str(path).strip()
  if not posixpath.isabs(path):
    path = posixpath.join(workdir or "/", path)
  return posixpath.normpath(path)


def allowed_write(path: str, workdir: str, home: str) -> bool:
  """True when `path` resolves under `workdir`, `home` or `/tmp` and is not denied."""
  full = resolve(path, workdir)
  if deny(full):
    return False
  roots = [r for r in (workdir, home, "/tmp") if r]
  return any(full == r.rstrip("/") or full.startswith(r.rstrip("/") + "/") for r in roots)
