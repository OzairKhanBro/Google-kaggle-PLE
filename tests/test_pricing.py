"""Frozen Kaggle price table (docs/research/05-kaggle-page-intel.md section 1)."""

import warnings

import pytest

from stamp import pricing
from stamp.llm import Usage


def test_pricing_neon_example():
  # 1,000,000 prompt tokens of which 200,000 cached, 50,000 output:
  # 800,000 * $3 + 200,000 * $0.15 + 50,000 * $15, per 1M tokens
  # = 2.40 + 0.03 + 0.75 = 3.18 USD
  usage = Usage(input_tokens=1_000_000, cache_read_tokens=200_000, output_tokens=50_000)
  assert pricing.price("gemini-4-neon", usage) == pytest.approx(3.18)


def test_hydrogen_is_half_of_neon():
  usage = Usage(input_tokens=1_000_000, cache_read_tokens=200_000, output_tokens=50_000)
  assert pricing.price("gemini-4-hydrogen", usage) == pytest.approx(1.59)


def test_model_api_prefix_and_case_are_ignored():
  usage = Usage(input_tokens=1_000_000, cache_read_tokens=0, output_tokens=0)
  assert pricing.price("google-cloud/Gemini-4-Neon", usage) == pytest.approx(3.0)


def test_cached_tokens_never_exceed_input():
  # 300k cached but only 200k input: cached is clamped, nothing goes negative
  usage = Usage(input_tokens=200_000, cache_read_tokens=300_000, output_tokens=0)
  assert pricing.price("gemini-4-neon", usage) == pytest.approx(200_000 * 0.15 / 1e6)


def test_no_cache_tier_charges_input_price():
  # gpt-oss-120b has no cached price (N/A): cached tokens cost the input rate
  usage = Usage(input_tokens=1_000_000, cache_read_tokens=1_000_000, output_tokens=0)
  assert pricing.price("gpt-oss-120b", usage) == pytest.approx(0.09)


def test_unknown_model_is_free_with_warning():
  pricing._WARNED.discard("fake")  # pylint: disable=protected-access
  usage = Usage(input_tokens=1_000_000, cache_read_tokens=0, output_tokens=1_000)
  with pytest.warns(UserWarning, match="no price"):
    assert pricing.price("fake", usage) == 0.0


def test_unknown_model_warns_once():
  """D1: serve.log repeated the warning on every model call."""
  pricing._WARNED.discard("fake-once")  # pylint: disable=protected-access
  usage = Usage(input_tokens=1, cache_read_tokens=0, output_tokens=1)
  with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    for _ in range(3):
      pricing.price("fake-once", usage)
  assert len([w for w in caught if "no price" in str(w.message)]) == 1


def test_all_eleven_models_priced():
  expected = {
      "gemini-4-carbon",
      "gemini-4-neon",
      "gemini-4-hydrogen",
      "gemini-4-argon",
      "gemini-3.8-flash",
      "gemini-3.1-pro-preview",
      "gemma-4-26b",
      "claude-opus-5-5",
      "gpt-oss-120b",
      "glm-5.2",
      "llama-4-maverick",
  }
  assert set(pricing.PRICES) == expected
