"""History: token estimate, two-stage compaction, notes/ledger survival."""

from __future__ import annotations

import copy

from stamp.config import Config
from stamp.context import History, SHRINK_CHARS
from stamp.llm import LLM
from tests.fakes import FakeSession, write_script


def tmp_cfg(tmp_path, **kw):
  return Config(out_dir=str(tmp_path / "out"), **kw)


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
  assert 1650 <= h.estimate_tokens() <= 1750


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


async def test_stage1_shrinks_old_tool_results_only(tmp_path):
  cfg = tmp_cfg(tmp_path, compact_at_tokens=11000, hard_compact_at=10_000_000)
  h = filled(cfg, n_tools=20, size=2000)  # ~ 20*2000/3.5 = 11.4k tokens
  assert h.estimate_tokens() > 11000
  before = copy.deepcopy(h.messages)
  assert await h.maybe_compact(llm=None) is True
  assert len(h.messages) == len(before) == 42
  tail, head = h.messages[-12:], h.messages[2:-12]
  assert tail == before[-12:]
  for m in head:
    if m["role"] == "tool":
      note = m["content"][SHRINK_CHARS:]
      assert "2002 chars originally" in note or "2003 chars originally" in note
      spilled = note.split("full text: ")[1].split(" (harness-side")[0]
      assert open(spilled).read() == before[h.messages.index(m)]["content"]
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


async def test_stage1_waits_until_it_frees_enough(tmp_path):
  """Past the threshold the cached prefix is rewritten in batches, not on every turn."""
  h = History(tmp_cfg(tmp_path))
  h.set_system("s" * 4000)
  h.set_task("t" * 40000)
  rewrites = turns = 0
  for k in range(200):
    before = [str(m["content"]) for m in h.messages]
    await h.maybe_compact(None)
    if h.estimate_tokens() >= h.cfg.compact_at_tokens or rewrites:
      turns += 1
    rewrites += [str(m["content"]) for m in h.messages] != before
    h.append({"role": "assistant", "content": "a" * 1500})
    h.append({"role": "tool", "tool_call_id": str(k), "content": "r" * 12000})
  assert rewrites >= 1 and turns > 60
  assert rewrites <= turns / 6


def test_estimate_follows_the_reported_prompt_size():
  h = History(Config())
  h.set_task("12.5 kN " * 5000)
  raw = h.estimate_tokens()
  h.observe(18000)
  assert abs(h.estimate_tokens() - 18000) <= 1 and raw < 12000
  h.observe(100)  # too small to calibrate on
  assert abs(h.estimate_tokens() - 18000) <= 1


def test_small_windows_get_smaller_results_and_summaries():
  cfg = Config.from_env({"MODEL_NAME": "gemma4:12b", "STAMP_CONTEXT_WINDOW": "49152"})
  assert cfg.result_chars == 6144
  assert Config.from_env({"MODEL_NAME": "gemini-4-neon"}).result_chars == 20000


async def test_small_window_trims_before_it_summarises(tmp_path):
  """Colab run 2026-12-24 (64k window): trimming and summarising shared one threshold, so it only summarised."""
  cfg = Config.from_env({"MODEL_NAME": "gemma4:12b", "STAMP_CONTEXT_WINDOW": "65536"})
  cfg.out_dir = str(tmp_path)
  assert cfg.hard_compact_at > 0.65 * 65536 and cfg.compact_at_tokens < cfg.hard_compact_at
  h = History(cfg)
  h.set_system("s" * 4000)
  h.set_task("t" * 25000)
  h.observe(18000)  # numeric text: real tokens run well above the estimate
  trims = 0
  for k in range(40):
    before = str(h.messages)
    await h.maybe_compact(None)
    trims += str(h.messages) != before and h.compactions == 0
    h.append({"role": "assistant", "content": "a" * 300})
    h.append({"role": "tool", "tool_call_id": str(k), "content": "7" * cfg.result_chars})
  assert trims >= 2, "old results are trimmed first"
  assert h.compactions <= 3, "200k tokens of reads through a 64k window: one summary per ~13 reads, not per ~6"
