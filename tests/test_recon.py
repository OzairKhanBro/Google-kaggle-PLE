"""Recon: deliverable parsing, tree/package probes, MCP index, vision probe, briefing markdown."""

from __future__ import annotations

import json

from stamp import recon
from stamp.config import Config
from stamp.llm import LLM
from tests.fakes import ExecSession, FakeOpenAI, api_error, chunks

INSTRUCTION = (
    "Design the footing. Save the final package to /filesystem/x__blind/output/submission.zip "
    "and save solution.py under output/. Inputs are in /filesystem/x__blind/input/plans.pdf. "
    "Do not touch /filesystem/x__blind/tests/check.py."
)


def test_briefing_parses_deliverable_paths():
  found = recon.deliverables(INSTRUCTION)
  assert "/filesystem/x__blind/output/submission.zip" in found
  assert "output/solution.py" in found
  assert not any("tests/" in p for p in found)


def test_deliverables_keeps_listed_extensions_and_skips_input_prose():
  text = "Write the memo to report.docx. The site is described in site.pdf (read it). Produce results/table.csv."
  found = recon.deliverables(text)
  assert "report.docx" in found and "results/table.csv" in found
  assert found == list(dict.fromkeys(found))  # no duplicates


def test_deliverables_drops_existing_inputs_unless_keyed():
  text = "Drawings are in /app/input/plans.pdf. Update /app/input/template.xlsx and save it in place."
  found = recon.deliverables(text, existing={"/app/input/plans.pdf", "/app/input/template.xlsx"})
  assert found == ["/app/input/template.xlsx"]


def _session(tree: str = "", pip_json: str | None = None, python: str = "3.11.4") -> ExecSession:
  s = ExecSession(instruction=INSTRUCTION, workdir="/filesystem/x__blind")
  s.on("python3 -c", lambda c: python if "version_info" in c else "")
  s.on("python3 -m pip", lambda c: pip_json if pip_json is not None else {"exit_code": 1, "output": "No module named pip"})
  s.on("find ", lambda c: tree)
  return s


TREE = "\n".join([
    "1200 /filesystem/x__blind/input/plans.pdf",
    "3400000 /filesystem/x__blind/input/model.ifc",
    "50 /filesystem/x__blind/README.md",
    "999 /filesystem/x__blind/tests/check.py",
    "77 /filesystem/x__blind/tools/mcp/server.py",
])


async def test_probe_collects_python_packages_and_tree():
  pip = json.dumps([{"name": "numpy", "version": "1.26.4"}, {"name": "six", "version": "1.16.0"}])
  s = _session(TREE, pip)
  b = await recon.probe(s, s.__dict__, llm=None)
  assert b.python == "3.11.4" and b.has_pip is True
  assert b.packages == {"numpy": "1.26.4", "six": "1.16.0"}
  paths = [p for p, _, _ in b.tree]
  assert "/filesystem/x__blind/input/model.ifc" in paths
  assert not any("/tests/" in p or "/tools/" in p for p in paths)
  kinds = {p: k for p, _, k in b.tree}
  assert kinds["/filesystem/x__blind/input/plans.pdf"] == "pdf"
  assert b.total_mb == round((1200 + 3400000 + 50) / 2**20, 2)
  assert b.vision_ok is True and b.mcp_index is None


async def test_probe_without_pip_falls_back_to_importlib():
  s = _session(TREE, None)
  s.on("python3 -c", lambda c: "3.10.1" if "version_info" in c else json.dumps({"ezdxf": "1.3"}))
  s.handlers.reverse()  # the new handler wins over the one from _session
  b = await recon.probe(s, {}, llm=None)
  assert b.has_pip is False and b.packages == {"ezdxf": "1.3"} and b.python_tag == "cp310"


async def test_vision_probe_failure_disables_images():
  cfg = Config(model_name="m", base_url="http://fake/v1", api_key="x")
  s = _session(TREE, None)
  llm = LLM(cfg, s, client=FakeOpenAI([api_error(400, "image input is not supported")]))
  b = await recon.probe(s, {}, llm=llm, cfg=cfg)
  assert b.vision_ok is False and cfg.vision_ok is False
  sent = llm.client.calls[0]["messages"][-1]["content"]
  assert any(part.get("type") == "image_url" for part in sent)


async def test_vision_probe_success_keeps_images_on():
  cfg = Config(model_name="m", base_url="http://fake/v1", api_key="x")
  s = _session(TREE, None)
  llm = LLM(cfg, s, client=FakeOpenAI([chunks("ok")]))
  b = await recon.probe(s, {}, llm=llm, cfg=cfg)
  assert b.vision_ok is True and cfg.vision_ok is True


async def test_vision_config_off_skips_probe():
  cfg = Config(model_name="m", base_url="http://fake/v1", api_key="x", vision="off")
  s = _session(TREE, None)
  llm = LLM(cfg, s, client=FakeOpenAI([]))
  b = await recon.probe(s, {}, llm=llm, cfg=cfg)
  assert b.vision_ok is False and llm.client.calls == []


async def test_mcp_index_lists_tools_per_server(monkeypatch):
  class FakeClient:
    def __init__(self, session, url, **kw):
      self.url = url

    async def initialize(self):
      return {}

    async def list_tools(self):
      if "bad" in self.url:
        raise RuntimeError("down")
      return [{"name": "get_weather", "description": "Current weather.\nMore text."},
              {"name": "list_pumps", "description": ""}]

  monkeypatch.setattr(recon.taskbridge, "MCPClient", FakeClient)
  s = _session(TREE, None)
  s.mcp_servers = [{"name": "weather", "url": "http://mcp/weather"}, {"url": "http://mcp/bad"}]
  b = await recon.probe(s, {}, llm=None)
  assert b.mcp_index == {"weather": [("get_weather", "Current weather."), ("list_pumps", "")]}


async def test_briefing_markdown_is_compact():
  pip = json.dumps([{"name": "numpy", "version": "1.26.4"}] + [{"name": f"pkg{i}", "version": "1"} for i in range(300)])
  big = "\n".join(f"{i * 1000} /filesystem/x__blind/input/f{i}.dxf" for i in range(2000))
  s = _session(big + "\n" + TREE, pip)
  s.mcp_servers = []
  b = await recon.probe(s, {}, llm=None)
  md = b.markdown()
  assert len(md) <= 3200
  assert "/filesystem/x__blind/output/submission.zip" in md
  assert "numpy 1.26.4" in md and "pkg7 " not in md and "300 other" in md
  assert "dxf" in md and "model.ifc" in md and "3.11.4" in md
