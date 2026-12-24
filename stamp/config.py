"""Every harness knob as an env var, so ablations are config-only.

`Config.from_env()` reads the evaluator's model variables (`MODEL_NAME`, else
the id after the provider prefix in `MODEL_API`,
`OPENAI_BASE_URL` / `MODEL_BASE_URL`, `OPENAI_API_KEY` / `MODEL_API_KEY`) and
one `STAMP_<FIELD>` variable per remaining field (see `ENV_NAMES`). Values are
parsed by the field's annotated type: bool accepts 1/true/yes/on.
"""

from __future__ import annotations

import dataclasses
import os
from typing import Any

_TRUE = {"1", "true", "yes", "on"}
PHASES = ("recon", "ledger", "verify")


def vision_capability(model: str) -> bool | None:
  name = model.lower().rsplit("/", 1)[-1]
  if name.startswith("gpt-oss"):
    return False
  if name.startswith(("gemini-", "claude-", "gemma-4", "gemma4", "llama-4-maverick")):
    return True
  return None


_LOCAL_HOSTS = ("localhost", "127.", "0.0.0.0", "[::1]", "host.docker.internal")


def _context_window(model: str, base_url: str = "") -> int | None:
  name = model.lower().rsplit("/", 1)[-1]
  if name.startswith("gemma4:"):
    host = base_url.split("://", 1)[-1].lower()
    if not host or host.startswith(_LOCAL_HOSTS):
      return 32768  # local Ollama default num_ctx recorded in the local runbook
    return 262144  # hosted gemma4 (Ollama cloud reports context_length 262144)
  for prefix, size in (("gpt-oss", 131072), ("gemma-4", 262144), ("claude-", 200000),
                       ("gemini-", 1048576), ("llama-4-maverick", 1048576)):
    if name.startswith(prefix):
      return size
  return None


@dataclasses.dataclass
class Config:
  """All runtime knobs. Field defaults are the spec defaults."""

  model_name: str = ""
  base_url: str = ""
  api_key: str = ""
  effort_plan: str = "high"
  effort_build: str = "medium"
  effort_verify: str = "high"
  effort_wrap_up: str = ""  # the last answer of a phase; "" = none for Gemma (its thinking is only on or off), else low
  max_output_tokens: int = 32000
  compact_at_tokens: int = 180000
  hard_compact_at: int = 400000
  result_chars: int = 20000
  # shares are of the 1 h soft budget (`max_total_sec`); Plan is measured from the end of Recon
  share_plan: float = 0.12
  share_skeleton_by: float = 0.30
  share_build_until: float = 0.60  # rev 2026-12-03: was 0.70, which made a second Fix round unreachable
  share_verify: float = 0.10
  min_fix_share: float = 0.10
  finish_margin_sec: int = 180
  vision: str = "auto"
  mirror_max_mb: int = 400  # rev: 1 GiB writable limit on both sides
  fake_llm: bool = False
  fake_script: str = ""
  # orchestrator / phase knobs
  phases: str = "full"  # comma set of recon,ledger,verify; "full" = all, "baseline" = none
  plan: str = "auto"  # auto follows the ledger ablation, on/off override independently
  recon_only: bool = False  # probe the container, log the briefing, stop ($0, no model call)
  briefing_log: bool = False  # also log the BRIEFING_BEGIN/END block during a normal run
  out_dir: str = "/tmp/stamp/out"  # harness-side: ledger.json, plan.md, gaps.md, spilled outputs
  ws_root: str = os.path.join(os.path.expanduser("~"), "ws")  # harness-side workspace mirror ($HOME/ws)
  site_dir: str = ""  # injected toolkit site dir inside the task container
  vision_ok: bool = True  # flipped off by the recon vision probe
  share_skeleton_gate: float = 0.25  # directive turn if no deliverable exists by then (0.35 left a small model no time)
  max_total_sec: int = 3600  # soft limit: phases are planned on this, not on the 6 h task timeout (0 = timeout)
  soft_grace_sec: int = 600  # one extension past the soft limit when a deliverable is missing or unfinished (0 = off)
  max_cost_usd: float = 20.0  # soft: past it the builder is told to finish and no fix round starts (0 = off)
  parallel_tools: int = 4  # read-only tool calls of one reply run concurrently, at most this many (1 = off)
  readers: bool = False  # STAMP_READERS=1 adds `read_docs`: parallel read-only sub-agents (unproven; ablation)
  max_fix_rounds: int = 2
  context_window: int = 0  # >0 overrides the per-model window that sets the compaction thresholds
  max_done_rejections: int = 3
  recon_timeout_sec: int = 600  # recon includes the mirror (<= 400 MB) and the document graph
  docgraph: bool = True  # STAMP_DOCGRAPH=0 disables the document graph (ablation E2b)
  docgraph_timeout_sec: int = 120  # time-box for building the graph over the mirror
  error_breaker: int = 3  # STAMP_ERROR_BREAKER: nudge after N identical tool errors, end the run at 2N (0 = off)
  sources_share: float = 0.60  # STAMP_SOURCES_SHARE: part of `compact_at_tokens` for the documents in the first message (0 = off)
  sources_max_tokens: int = 40000  # and at most this much, whatever the window
  register_ids: bool = True  # STAMP_REGISTER_IDS=0 disables the register-ID completeness check (plan 07 T1)
  hooks: dict = dataclasses.field(default_factory=dict)  # tool hooks (ledger/note), not from env

  def __post_init__(self) -> None:
    if not self.effort_wrap_up:
      self.effort_wrap_up = "none" if self.model_name.lower().rsplit("/", 1)[-1].startswith("gemma") else "low"
    if self.vision.strip().lower() in ("off", "0", "false", "no") or vision_capability(self.model_name) is False:
      self.vision_ok = False

  def phase_set(self) -> set[str]:
    """Enabled optional phases: subset of {recon, ledger, verify}."""
    raw = (self.phases or "full").strip().lower()
    if raw in ("full", "all", ""):
      return set(PHASES)
    if raw in ("baseline", "none"):
      return set()
    return {p.strip() for p in raw.split(",") if p.strip() in PHASES}

  @classmethod
  def from_env(cls, env: dict[str, str] | None = None) -> "Config":
    """Builds a `Config` from `env` (default `os.environ`).

    Args:
      env: Mapping to read; `os.environ` when omitted.

    Returns:
      The populated `Config`.
    """
    env = os.environ if env is None else env
    values: dict[str, Any] = {
        "model_name": env.get("MODEL_NAME") or (env.get("MODEL_API") or "").split("/", 1)[-1],
        "base_url": env.get("OPENAI_BASE_URL") or env.get("MODEL_BASE_URL") or "",
        "api_key": env.get("OPENAI_API_KEY") or env.get("MODEL_API_KEY") or "",
    }
    for field in dataclasses.fields(cls):
      if field.name in values or field.default is dataclasses.MISSING:
        continue
      raw = env.get(ENV_NAMES[field.name])
      if raw is None or raw == "":
        continue
      values[field.name] = _parse(field.type, raw, field.default)
    window = values.get("context_window") or _context_window(values["model_name"], values["base_url"])
    if window is not None:
      # Small windows: a summary costs minutes on a slow server and the files are read again after it, so use
      # most of the window, keep single results small, and let the free trimming step act well before a summary.
      # One reply of 16k tokens is 17 minutes at 16 tokens/s, and a reply cut at the limit is lost.
      output = values.setdefault("max_output_tokens", min(cls.max_output_tokens, window // 8 if window > 131072 else min(6144, window // 8)))
      values.setdefault("hard_compact_at", min(cls.hard_compact_at, max(1024, int(window * 0.85) - output)))
      values.setdefault("compact_at_tokens", min(cls.compact_at_tokens, int(window * 0.55)))
      values.setdefault("result_chars", min(cls.result_chars, window // 8))
      if "STAMP_COMPACT_AT_TOKENS" not in env:
        values["compact_at_tokens"] = min(values["compact_at_tokens"], int(values["hard_compact_at"] * 0.75))
    return cls(**values)


def _parse(kind: Any, raw: str, default: Any) -> Any:
  kind = kind if isinstance(kind, str) else getattr(kind, "__name__", str(kind))
  if kind == "bool" or isinstance(default, bool):
    return raw.strip().lower() in _TRUE
  if kind == "int" or isinstance(default, int):
    return int(float(raw))
  if kind == "float" or isinstance(default, float):
    return float(raw)
  return raw


ENV_NAMES: dict[str, str] = {
    "model_name": "MODEL_NAME",
    "base_url": "OPENAI_BASE_URL",
    "api_key": "OPENAI_API_KEY",
    **{
        f.name: f"STAMP_{f.name.upper()}"
        for f in dataclasses.fields(Config)
        if f.name not in ("model_name", "base_url", "api_key") and f.default is not dataclasses.MISSING
    },
}
