"""Every harness knob as an env var, so ablations are config-only.

`Config.from_env()` reads the evaluator's model variables (`MODEL_NAME`,
`OPENAI_BASE_URL` / `MODEL_BASE_URL`, `OPENAI_API_KEY` / `MODEL_API_KEY`) and
one `STAMP_<FIELD>` variable per remaining field (see `ENV_NAMES`). Values are
parsed by the field's annotated type: bool accepts 1/true/yes/on.
"""

from __future__ import annotations

import dataclasses
import os
from typing import Any

_TRUE = {"1", "true", "yes", "on"}


@dataclasses.dataclass
class Config:
  """All runtime knobs. Field defaults are the spec defaults."""

  model_name: str = ""
  base_url: str = ""
  api_key: str = ""
  effort_plan: str = "high"
  effort_build: str = "medium"
  effort_verify: str = "high"
  max_output_tokens: int = 32000
  compact_at_tokens: int = 180000
  hard_compact_at: int = 400000
  result_chars: int = 20000
  share_plan: float = 0.08
  share_skeleton_by: float = 0.20
  share_build_until: float = 0.70
  share_verify: float = 0.12
  min_fix_share: float = 0.15
  finish_margin_sec: int = 300
  vision: str = "auto"
  mirror_max_mb: int = 600
  fake_llm: bool = False
  fake_script: str = ""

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
        "model_name": env.get("MODEL_NAME", ""),
        "base_url": env.get("OPENAI_BASE_URL") or env.get("MODEL_BASE_URL") or "",
        "api_key": env.get("OPENAI_API_KEY") or env.get("MODEL_API_KEY") or "",
    }
    for field in dataclasses.fields(cls):
      if field.name in values:
        continue
      raw = env.get(ENV_NAMES[field.name])
      if raw is None or raw == "":
        continue
      values[field.name] = _parse(field.type, raw, field.default)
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
        if f.name not in ("model_name", "base_url", "api_key")
    },
}
