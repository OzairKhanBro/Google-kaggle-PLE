"""WebSocket entry point for the STAMP harness (submission.yaml `serve`).

`taskbridge.run(solve)` listens on `0.0.0.0:$PORT`, builds one `Session` per
task connection and sends `done` with the final message `solve` returns (or
`session.final_message` on cancel / error). All real work happens in
`stamp.orchestrator.run`.
"""

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
  sys.path.insert(0, ROOT)

from stamp import orchestrator  # noqa: E402
from stamp import taskbridge  # noqa: E402


async def solve(session: taskbridge.Session) -> str:
  """Runs one task to completion and returns the final message.

  Args:
    session: Active `taskbridge.Session` for the task.

  Returns:
    The summary passed to the graders in the `done` frame.
  """
  await orchestrator.run(session)
  return session.final_message


def main() -> None:
  """Serves `solve` on `$PORT` until interrupted."""
  taskbridge.run(solve)


if __name__ == "__main__":
  main()
