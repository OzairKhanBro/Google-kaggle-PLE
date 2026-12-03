"""History: token estimate, two-stage compaction, notes/ledger survival."""

from __future__ import annotations

import copy

from stamp.config import Config
from stamp.context import History, SHRINK_CHARS
from stamp.llm import LLM
from tests.fakes import FakeSession, write_script


def filled(cfg, n_tools=20, size=2000) -> History:
  """system + task + n assistant/tool pairs, each tool result `size` chars."""
  h = History(cfg)
  h.set_system("You are an engineer.")
  h.set_task("Design the beam.")
  for k in range(n_tools):
    h.append({
        "role": "assistant", "content": None,
        "tool_calls": [{"id": f"c{k}", "type": "function",
                        "function": {"name": "bash", "arguments": "{}"}}],
    })
    h.append({"role": "tool", "tool_call_id": f"c{k}", "name": "bash", "content": f"{k}:" + "y" * size})
  return h


def test_estimate_tokens_counts_chars_and_images():
  h = History(Config())
  h.append({"role": "user", "content": "a" * 350})
  assert 90 <= h.estimate_tokens() <= 110
  h.append({"role": "user", "content": [
      {"type": "text", "text": "b" * 35},
      {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "Z" * 50_000}},
  ]})
  assert 1090 <= h.estimate_tokens() <= 1150


def test_set_system_and_task_positions():
  h = History(Config())
  h.set_task("do it")
  h.set_system("sys")
  assert [m["role"] for m in h.messages] == ["system", "user"]
  h.set_system("sys2")
  assert h.messages[0]["content"] == "sys2" and len(h.messages) == 2


async def test_no_compaction_below_threshold():
  cfg = Config()
  h = filled(cfg, n_tools=5)
  before = copy.deepcopy(h.messages)
  assert await h.maybe_compact(llm=None) is False
  assert h.messages == before


async def test_stage1_shrinks_old_tool_results_only():
  cfg = Config(compact_at_tokens=5000, hard_compact_at=10_000_000)
  h = filled(cfg, n_tools=20, size=2000)  # ~ 20*2000/3.5 = 11.4k tokens
  assert h.estimate_tokens() > 5000
  before = copy.deepcopy(h.messages)
  assert await h.maybe_compact(llm=None) is True
  assert len(h.messages) == len(before) == 42
  tail, head = h.messages[-12:], h.messages[2:-12]
  assert tail == before[-12:]
  for m in head:
    if m["role"] == "tool":
      assert len(m["content"]) <= SHRINK_CHARS + 80
      assert m["content"].startswith(before[h.messages.index(m)]["content"][:SHRINK_CHARS])
    else:
      assert m == before[h.messages.index(m)]
  assert h.messages[:2] == before[:2]
  # idempotent: a second pass changes nothing
  after = copy.deepcopy(h.messages)
  await h.maybe_compact(llm=None)
  assert h.messages == after


async def test_compaction_preserves_notes_and_tail(tmp_path):
  cfg = Config(
      compact_at_tokens=1000, hard_compact_at=5000, fake_llm=True,
      fake_script=write_script(tmp_path / "s.json", [
          {"text": "## Done\n- bash ran 20 times\n## Key numbers\n- M = 120 kNm\n## Open items\n- none"}
      ]),
  )
  llm = LLM(cfg, FakeSession())
  h = filled(cfg, n_tools=20, size=2000)
  h.notes.append("Use ASCE 7-22 section 12.8 for base shear.")
  h.ledger_text = "| C1 | V <= 100 kN | open |"
  before = copy.deepcopy(h.messages)
  assert await h.maybe_compact(llm) is True
  assert h.messages[-8:] == before[-8:]
  assert h.messages[0] == before[0]
  assert h.messages[1] == before[1]
  middle = "\n".join(str(m["content"]) for m in h.messages[2:-8])
  assert "ASCE 7-22 section 12.8" in middle
  assert "V <= 100 kN" in middle
  assert "M = 120 kNm" in middle
  assert len(h.messages) < len(before)
  # the tail never starts with an orphaned tool message
  first_tail = h.messages[len(h.messages) - 8]
  roles = [m["role"] for m in h.messages]
  idx = roles.index("tool", 2)
  assert h.messages[idx - 1]["role"] == "assistant"
  assert first_tail["role"] in ("assistant", "tool", "user")
  summary_call = llm.calls[0]
  assert summary_call["tool_choice"] == "none" and summary_call["tools"] == []
  assert h.compactions == 1


async def test_force_compacts_even_below_threshold(tmp_path):
  cfg = Config(fake_llm=True, fake_script=write_script(tmp_path / "s.json", [{"text": "## Done\nx"}]))
  llm = LLM(cfg, FakeSession())
  h = filled(cfg, n_tools=10, size=100)
  n = len(h.messages)
  assert await h.maybe_compact(llm, force=True) is True
  assert len(h.messages) < n
  assert h.messages[-8:] != [] and "## Done" in "\n".join(str(m["content"]) for m in h.messages)


async def test_stage2_survives_llm_failure(tmp_path):
  cfg = Config(hard_compact_at=100)

  class BrokenLLM:
    async def chat(self, *a, **k):
      raise RuntimeError("down")

  h = filled(cfg, n_tools=10, size=500)
  before = copy.deepcopy(h.messages)
  assert await h.maybe_compact(BrokenLLM()) is True
  assert h.messages[-8:] == before[-8:] and len(h.messages) < len(before)
