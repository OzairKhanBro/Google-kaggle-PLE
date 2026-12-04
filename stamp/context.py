"""Conversation history with two-stage compaction (spec 3.4).

`History(cfg)` is append-only between compactions so the prefix stays stable
for provider-side caching. `maybe_compact(llm)`:

- stage 1 at `cfg.compact_at_tokens`: tool results older than the last
  `KEEP_RECENT` messages are shrunk to `SHRINK_CHARS` chars;
- stage 2 at `cfg.hard_compact_at` (or `force=True` after a context-full
  400): the LLM writes a structured summary (`## Done`, `## Key numbers`,
  `## Open items`) and the history is rebuilt as
  `[system, task, notes, ledger, summary, last KEEP_TAIL messages]`.

`notes` and `ledger_text` live out of band and are re-injected at stage 2,
so a `note` or ledger row survives any compaction.
"""

from __future__ import annotations

import json
import re
from typing import Any

KEEP_RECENT = 12  # stage 1 leaves this many newest messages alone
KEEP_TAIL = 8  # stage 2 keeps this many newest messages verbatim
SHRINK_CHARS = 400
IMAGE_TOKENS = 1000
MAX_IMAGE_URL_CHARS = 6 * 1024**2
CHARS_PER_TOKEN = 3.5
SUMMARY_MAX_CHARS = 240_000  # transcript sent to the summariser
SUMMARY_ITEM_CHARS = 3_000
SUMMARY_OUTPUT_TOKENS = 4_000
SHRUNK_MARK = "\n[... shrunk at compaction; {n} chars originally]"
SUMMARY_PROMPT = (
    "The conversation below is an engineering agent's transcript that no longer fits the "
    "context window. Write a dense summary for the agent to continue from, with exactly these "
    "headings: `## Done` (what was read, computed, written: file paths and tool outcomes), "
    "`## Key numbers` (every quantity with units and where it came from), `## Open items` "
    "(what remains, known failures, constraints still unchecked). Keep file paths, formulas, "
    "code clauses and numbers exact. No preamble.\n\n<transcript>\n{transcript}\n</transcript>"
)


class History:
  """Messages for one task, plus durable notes and ledger text."""

  def __init__(self, cfg: Any):
    self.cfg = cfg
    self.messages: list[dict[str, Any]] = []
    self.notes: list[str] = []
    self.ledger_text: str = ""
    self.task: str | None = None
    self.compactions = 0
    self.summaries: list[str] = []

  # --- building ---------------------------------------------------------------

  def set_system(self, text: str) -> None:
    """Sets (or replaces) the system message at index 0."""
    if self.messages and self.messages[0].get("role") == "system":
      self.messages[0] = {"role": "system", "content": text}
    else:
      self.messages.insert(0, {"role": "system", "content": text})

  def set_task(self, text: str) -> None:
    """Records the task user message; appended once, preserved by compaction."""
    first = self.task is None
    self.task = text
    if first:
      self.messages.append({"role": "user", "content": text})

  def append(self, message: dict[str, Any]) -> None:
    self.messages.append(message)

  def add_note(self, text: str) -> None:
    self.notes.append(text)

  # --- size -------------------------------------------------------------------

  def estimate_tokens(self) -> int:
    """Approximate token use, including a size-based allowance for images."""
    total = 0.0
    for m in self.messages:
      content = m.get("content")
      if isinstance(content, list):
        for part in content:
          if isinstance(part, dict) and part.get("type") == "image_url":
            total += max(IMAGE_TOKENS, len(part.get("image_url", {}).get("url", "")) / 32)
          else:
            total += len(json.dumps(part, default=str)) / CHARS_PER_TOKEN
        rest = {k: v for k, v in m.items() if k != "content"}
        total += len(json.dumps(rest, default=str)) / CHARS_PER_TOKEN
      elif isinstance(content, str):
        total += (len(content) + len(json.dumps({k: v for k, v in m.items() if k != "content"},
                                               default=str))) / CHARS_PER_TOKEN
      else:
        total += len(json.dumps(m, default=str)) / CHARS_PER_TOKEN
    return int(total)

  # --- compaction ---------------------------------------------------------------

  async def maybe_compact(self, llm: Any, force: bool = False) -> bool:
    """Compacts when over a threshold (or `force`); True when anything changed."""
    images_changed = self._trim_images()
    tokens = self.estimate_tokens()
    if force or tokens >= int(self.cfg.hard_compact_at):
      return await self._stage2(llm) or images_changed
    if tokens >= int(self.cfg.compact_at_tokens):
      return self._stage1() or images_changed
    return images_changed

  def _trim_images(self) -> bool:
    remaining = MAX_IMAGE_URL_CHARS
    changed = False
    for m in reversed(self.messages):
      content = m.get("content")
      if not isinstance(content, list):
        continue
      for i in reversed(range(len(content))):
        part = content[i]
        if not isinstance(part, dict) or part.get("type") != "image_url":
          continue
        size = len(part.get("image_url", {}).get("url", ""))
        if size <= remaining:
          remaining -= size
        else:
          content[i] = {"type": "text", "text": "[image removed to fit the request size limit]"}
          changed = True
    return changed

  def _stage1(self) -> bool:
    changed = False
    for m in self.messages[: max(0, len(self.messages) - KEEP_RECENT)]:
      content = m.get("content")
      if isinstance(content, list):
        for i, part in enumerate(content):
          if isinstance(part, dict) and part.get("type") == "image_url":
            content[i] = {"type": "text", "text": "[image omitted from compacted history]"}
            changed = True
      if m.get("role") != "tool" or not isinstance(content, str):
        continue
      if len(content) <= SHRINK_CHARS or content.endswith("originally]"):
        continue
      m["content"] = content[:SHRINK_CHARS] + SHRUNK_MARK.format(n=len(content))
      changed = True
    return changed

  async def _stage2(self, llm: Any) -> bool:
    head, middle, tail = self._split()
    if not middle:
      return False
    summary = await self._summarize(llm, middle)
    self.summaries.append(summary)
    rebuilt = list(head)
    if self.notes:
      rebuilt.append({"role": "user", "content": "## Notes (durable, written by you earlier)\n" +
                      "\n".join(f"- {n}" for n in self.notes)})
    if self.ledger_text:
      rebuilt.append({"role": "user", "content": "## Constraint ledger\n" + self.ledger_text})
    rebuilt.append({"role": "user", "content":
                    "## Context summary (earlier conversation was compacted)\n" + summary})
    rebuilt.extend(tail)
    self.messages = rebuilt
    self.compactions += 1
    return True

  def _split(self) -> tuple[list[dict], list[dict], list[dict]]:
    """(head = system + task, middle = to summarise, tail = kept verbatim)."""
    n_head = 0
    if self.messages and self.messages[0].get("role") == "system":
      n_head = 1
    if len(self.messages) > n_head and self.task is not None \
        and self.messages[n_head].get("role") == "user" and self.messages[n_head].get("content") == self.task:
      n_head += 1
    body = self.messages[n_head:]
    if len(body) <= KEEP_TAIL:
      return self.messages[:n_head], [], body
    cut = len(body) - KEEP_TAIL
    # never orphan tool results: back up to the assistant message that called them
    while cut > 0 and body[cut].get("role") == "tool":
      cut -= 1
    return self.messages[:n_head], body[:cut], body[cut:]

  async def _summarize(self, llm: Any, middle: list[dict[str, Any]]) -> str:
    transcript = _transcript(middle)
    if llm is None:
      return _fallback(middle)
    try:
      reply = await llm.chat(
          [{"role": "user", "content": SUMMARY_PROMPT.format(transcript=transcript)}],
          [], effort="low", max_output_tokens=SUMMARY_OUTPUT_TOKENS, tool_choice="none",
          phase="compact",
      )
      text = (reply.text or "").strip()
      return text if text else _fallback(middle)
    except Exception as exc:  # pylint: disable=broad-except
      return _fallback(middle) + f"\n(summariser failed: {type(exc).__name__})"


def _render(m: dict[str, Any]) -> str:
  role = m.get("role", "?")
  content = m.get("content")
  if isinstance(content, list):
    parts = [p.get("text", "") if p.get("type") == "text" else "[image]" for p in content if isinstance(p, dict)]
    text = "\n".join(parts)
  else:
    text = "" if content is None else str(content)
  for call in m.get("tool_calls") or []:
    fn = call.get("function") or {}
    text += f"\n[call {fn.get('name')}({str(fn.get('arguments', ''))[:500]})]"
  if role == "tool":
    text = re.sub(r"\n\[time left: \d+m\]$", "", text)
  return f"{role}: {_middle(text, SUMMARY_ITEM_CHARS)}"


def _middle(text: str, limit: int) -> str:
  if len(text) <= limit:
    return text
  half = limit // 2
  return text[:half] + f"\n[... {len(text) - 2 * half} chars omitted ...]\n" + text[-half:]


def _transcript(middle: list[dict[str, Any]]) -> str:
  lines = [_render(m) for m in middle]
  text = "\n\n".join(lines)
  return _middle(text, SUMMARY_MAX_CHARS)


def _fallback(middle: list[dict[str, Any]]) -> str:
  """Summary without a model: the assistant's own last statements and calls."""
  said = [_render(m) for m in middle if m.get("role") == "assistant"]
  body = "\n".join(said[-20:])
  return "## Done\n(no model summary available; last assistant turns follow)\n" + _middle(body, 8000) + \
      "\n## Key numbers\n(see the ledger and notes)\n## Open items\n(re-check deliverables)"
