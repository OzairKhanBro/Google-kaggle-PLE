"""Config knobs added by the A6 revision: mirror root/size and the document graph switch."""

from __future__ import annotations

import os

from stamp import config


def test_rev_defaults():
  cfg = config.Config()
  assert cfg.mirror_max_mb == 400
  assert cfg.ws_root == os.path.join(os.path.expanduser("~"), "ws")
  assert cfg.docgraph is True and cfg.docgraph_timeout_sec == 240


def test_docgraph_env_knob():
  assert config.ENV_NAMES["docgraph"] == "STAMP_DOCGRAPH"
  assert config.ENV_NAMES["docgraph_timeout_sec"] == "STAMP_DOCGRAPH_TIMEOUT_SEC"
  cfg = config.Config.from_env({"STAMP_DOCGRAPH": "0", "STAMP_DOCGRAPH_TIMEOUT_SEC": "30"})
  assert cfg.docgraph is False and cfg.docgraph_timeout_sec == 30


def test_cloud_gemma4_uses_its_full_window():
  """D1 wind shakedown: Ollama-cloud gemma4:31b got the 32k local window and compacted every turn."""
  cfg = config.Config.from_env({"MODEL_NAME": "gemma4:31b", "MODEL_BASE_URL": "https://ollama.com/v1"})
  assert cfg.compact_at_tokens == int(262144 * 0.55)
  assert cfg.hard_compact_at == int(262144 * 0.75) - cfg.max_output_tokens


def test_local_gemma4_keeps_the_ollama_default_window():
  cfg = config.Config.from_env({"MODEL_NAME": "gemma4:26b", "MODEL_BASE_URL": "http://localhost:11434/v1"})
  assert cfg.hard_compact_at == int(32768 * 0.75) - 32768 // 4


def test_context_window_override():
  cfg = config.Config.from_env({"MODEL_NAME": "gemma4:26b", "MODEL_BASE_URL": "http://localhost:11434/v1",
                                "STAMP_CONTEXT_WINDOW": "131072"})
  assert cfg.context_window == 131072
  assert cfg.hard_compact_at == int(131072 * 0.75) - cfg.max_output_tokens


def test_model_name_falls_back_to_model_api():
  cfg = config.Config.from_env({"MODEL_API": "google-cloud/gemini-4-neon"})
  assert cfg.model_name == "gemini-4-neon"
  cfg = config.Config.from_env({"MODEL_API": "google-cloud/gemini-4-neon", "MODEL_NAME": "x"})
  assert cfg.model_name == "x"


def test_error_breaker_knob():
  assert config.Config().error_breaker == 3
  assert config.Config.from_env({"STAMP_ERROR_BREAKER": "0"}).error_breaker == 0


def test_register_ids_knob():
  assert config.Config().register_ids is True
  assert config.ENV_NAMES["register_ids"] == "STAMP_REGISTER_IDS"
  assert config.Config.from_env({"STAMP_REGISTER_IDS": "0"}).register_ids is False
