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
