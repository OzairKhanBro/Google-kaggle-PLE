"""Frozen Kaggle price table and per-call cost in USD.

Source: Kaggle discussion 761530 (staff, "Model Pricing Clarification"),
captured in `docs/research/05-kaggle-page-intel.md` section 1. Scoring uses
this table even if provider list prices change; it only gains new models.

Prices are USD per 1M tokens: `(input, output, cached_input)`. A model with
no cached-input tier (N/A on the table) charges cached tokens at the input
rate. The >200K-context tier of `gemini-3.1-pro-preview` is not modelled.

Cost formula (research 05, inferred from the Overview):
    cost = (uncached_in * P_in + cached_in * P_cache + out * P_out) / 1e6
"""

from __future__ import annotations

import warnings
from typing import NamedTuple

from stamp.llm import Usage


class Price(NamedTuple):
  input: float
  output: float
  cached: float


PRICES: dict[str, Price] = {
    "gemini-4-carbon": Price(4.00, 20.00, 0.20),
    "gemini-4-neon": Price(3.00, 15.00, 0.15),
    "gemini-4-hydrogen": Price(1.50, 7.50, 0.075),
    "gemini-4-argon": Price(4.00, 20.00, 0.20),
    "gemini-3.8-flash": Price(1.50, 7.50, 0.15),
    "gemini-3.1-pro-preview": Price(2.00, 12.00, 0.20),
    "gemma-4-26b": Price(0.15, 0.60, 0.015),
    "claude-opus-5-5": Price(4.00, 20.00, 0.20),
    "gpt-oss-120b": Price(0.09, 0.36, 0.09),  # cached: N/A -> input rate
    "glm-5.2": Price(1.40, 4.40, 0.14),
    "llama-4-maverick": Price(0.35, 1.15, 0.35),  # cached: N/A -> input rate
}

def normalize(model_name: str) -> str:
  """Returns the table key for `model_name` (`google-cloud/X` -> `x`)."""
  return model_name.rsplit("/", 1)[-1].strip().lower()


_WARNED: set[str] = set()  # unpriced models already reported (warn once per model)


def price(model_name: str, usage: Usage) -> float:
  """Returns the USD cost of one model call.

  Args:
    model_name: `MODEL_NAME` or `model_api` (`google-cloud/gemini-4-neon`).
    usage: Token counts; `input_tokens` includes the cached tokens.

  Returns:
    Cost in USD; `0.0` (with a `UserWarning`, once per model) for a
    model missing from the table.
  """
  key = normalize(model_name)
  tier = PRICES.get(key)
  if tier is None:
    if key in _WARNED:
      return 0.0
    _WARNED.add(key)
    warnings.warn(f"no price for model {model_name!r}: cost counted as 0.0", UserWarning)
    return 0.0
  cached = max(0, min(int(usage.cache_read_tokens), int(usage.input_tokens)))
  uncached = max(0, int(usage.input_tokens) - cached)
  out = max(0, int(usage.output_tokens))
  return (uncached * tier.input + cached * tier.cached + out * tier.output) / 1e6
