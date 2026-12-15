"""Recon: deliverable parsing, tree/package probes, MCP index, vision probe, briefing markdown."""

from __future__ import annotations

import asyncio
import json
import os
import time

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


def test_create_named_file_in_workdir():
  assert recon.deliverables("Create a file named `memo.txt` in the current working directory (`/app`).") == ["memo.txt"]


def test_output_locations_exclude_named_input_and_dedupe_alias():
  text = "Read task.md first and write to /app/output/result.zip. Save output/result.zip."
  assert recon.deliverables(text, ["/app/task.md"], "/app") == ["/app/output/result.zip"]
  assert recon.deliverables("Save the answer under `output/` in this workspace.") == ["output/"]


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


async def test_probe_records_machine_arch():
  s = _session(TREE, None)
  s.on("uname -m", lambda c: "arm64\n")
  assert (await recon.probe(s, {}, llm=None)).arch == "aarch64"
  s = _session(TREE, None)
  s.on("uname -m", lambda c: "x86_64\n")
  assert (await recon.probe(s, {}, llm=None)).arch == "x86_64"
  assert (await recon.probe(_session(TREE, None), {}, llm=None)).arch == ""  # unknown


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


# --- [rev] concurrency, mirror ownership and the document graph ----------------------


class _FakeWS:
  """Workspace double: `mirror` sleeps, then writes one markdown file into `root`."""

  delay = 0.15
  ok = True

  def __init__(self, session, workdir, root):
    self.session, self.workdir, self.root = session, workdir, root
    self.mirrored = False

  async def mirror(self, max_mb):
    await asyncio.sleep(self.delay)
    if not self.ok:
      return False
    os.makedirs(os.path.join(self.root, "input"), exist_ok=True)
    with open(os.path.join(self.root, "input", "spec.md"), "w", encoding="utf-8") as fh:
      fh.write("# Spec\nFoundation plan: see S-201. Unit AHU-1 on level 2.\n")
    self.mirrored = True
    return True

  def local(self, path):
    return None


async def _fake_ship(session, briefing, cfg=None):
  await asyncio.sleep(0.15)
  if cfg is not None:
    cfg.site_dir = "/tmp/stamp/site"
  return "/tmp/stamp/site"


class _SlowLLM:
  async def chat(self, *args, **kwargs):
    await asyncio.sleep(0.15)
    return None


def _cfg(tmp_path, **kw) -> Config:
  cfg = Config(model_name="m", base_url="http://fake/v1", api_key="x")
  cfg.ws_root, cfg.out_dir = str(tmp_path / "ws"), str(tmp_path / "out")
  for k, v in kw.items():
    setattr(cfg, k, v)
  return cfg


async def test_recon_branches_run_concurrently(tmp_path):
  cfg = _cfg(tmp_path, docgraph=False)
  s = _session(TREE, None)
  t0 = time.monotonic()
  b = await recon.probe(s, {}, llm=_SlowLLM(), cfg=cfg, workspace=_FakeWS, ship=_fake_ship)
  wall = time.monotonic() - t0
  assert wall < 0.35, f"mirror, inject and vision ran serially ({wall:.2f}s)"
  assert isinstance(b.workspace, _FakeWS) and b.workspace.mirrored is True
  assert b.site_dir == "/tmp/stamp/site" and cfg.site_dir == "/tmp/stamp/site"
  assert b.vision_ok is True and b.docgraph_index == ""


async def test_recon_builds_docgraph_after_mirror(tmp_path):
  cfg = _cfg(tmp_path)
  s = _session(TREE, None)
  b = await recon.probe(s, {}, llm=None, cfg=cfg, workspace=_FakeWS, ship=None)
  assert "S-201" in b.docgraph_index and "AHU-1" in b.docgraph_index
  assert os.path.isfile(os.path.join(cfg.out_dir, "docgraph.json"))
  assert "S-201" in b.markdown() and "doc_find" in b.markdown()
  assert any("docgraph" in line for line in s.logs)


async def test_recon_docgraph_knob_off_and_unmirrored(tmp_path, monkeypatch):
  cfg = _cfg(tmp_path, docgraph=False)
  s = _session(TREE, None)
  b = await recon.probe(s, {}, llm=None, cfg=cfg, workspace=_FakeWS, ship=None)
  assert b.docgraph_index == "" and not os.path.exists(os.path.join(cfg.out_dir, "docgraph.json"))
  monkeypatch.setattr(_FakeWS, "ok", False)
  cfg = _cfg(tmp_path / "b")
  b = await recon.probe(s, {}, llm=None, cfg=cfg, workspace=_FakeWS, ship=None)
  assert b.workspace is None and b.docgraph_index == ""


async def test_recon_survives_mirror_and_ship_failures(tmp_path):
  class Boom(_FakeWS):
    async def mirror(self, max_mb):
      raise RuntimeError("tar missing")

  async def bad_ship(session, briefing, cfg=None):
    raise RuntimeError("no space")

  cfg = _cfg(tmp_path)
  s = _session(TREE, None)
  b = await recon.probe(s, {}, llm=None, cfg=cfg, workspace=Boom, ship=bad_ship)
  assert b.workspace is None and b.site_dir == "" and b.python == "3.11.4"
  assert any("tar missing" in line for line in s.logs) and any("no space" in line for line in s.logs)


# --- [rev] task kind and discipline hint (A6) -------------------------------------------


def test_task_kind_world_from_mcp_or_roots():
  blind = "Save the calc to /app/output/calc.xlsx."
  assert recon.classify_kind(blind, ["/app/output/calc.xlsx"], []) == "blind"
  # any MCP server makes it a world task
  assert recon.classify_kind(blind, ["/app/output/calc.xlsx"], [{"name": "crm", "url": "http://mcp/crm"}]) == "world"
  # a deliverable that is a directory root (trailing slash, no extension, or app state)
  assert recon.classify_kind("Update the drawings under /app/output/.", ["/app/output/"], []) == "world"
  assert recon.classify_kind("Fix the project in /filesystem/proj.", ["/filesystem/proj"], []) == "world"
  assert recon.classify_kind("Edit the app state.", ["/app/.apps_data/db.json"], []) == "world"
  # the instruction alone naming a root (no parsed deliverables) also counts
  assert recon.classify_kind("Organise the files under /filesystem/ as described.", [], []) == "world"


def test_task_kind_geometry_from_ifc_deliverable():
  assert recon.classify_kind("Export the model to /app/output/model.ifc.", ["/app/output/model.ifc"], []) == "geometry"
  routing = "Write solution.py under output/ that routes the duct around the clash with the beam in the IFC model."
  assert recon.classify_kind(routing, ["output/solution.py"], []) == "geometry"
  plain = "Write solution.py under output/ that computes the footing bearing pressure."
  assert recon.classify_kind(plain, ["output/solution.py"], []) == "blind"
  # world wins over geometry when both apply
  assert recon.classify_kind(routing, ["output/solution.py", "/app/output/"], []) == "world"
  assert recon.classify_kind(routing, ["output/model.ifc"], [{"url": "http://mcp/x"}]) == "world"


def test_discipline_hint_from_keywords():
  assert recon.discipline_hint("Size the beam and column for the factored moment and shear; check deflection.") == "structural"
  assert recon.discipline_hint("Select the feeder conduit and breaker; check ampacity and voltage drop per NEC.") == "electrical"
  assert recon.discipline_hint("Size the supply duct and the pump head for the chiller loop; HVAC per ASHRAE.") == "mechanical"
  assert recon.discipline_hint("Design the stormwater culvert and the pavement section for the site grading.") == "civil"
  assert recon.discipline_hint("Write a short memo.") == ""


async def test_probe_sets_kind_and_discipline():
  s = _session(TREE, None)  # INSTRUCTION: submission.zip + solution.py, no MCP, footing design
  b = await recon.probe(s, {}, llm=None)
  assert b.kind == "blind" and b.discipline_hint == "structural"
  assert "blind" in b.markdown() and "structural" in b.markdown()
  s2 = _session(TREE, None)
  s2.instruction = "Export the storeys to /filesystem/x__blind/output/model.ifc and route the pipe."
  b2 = await recon.probe(s2, {}, llm=None)
  assert b2.kind == "geometry"


PLE_INSTRUCTION = (
    "You are working in `/filesystem/x__blind`. The project documents are under `/filesystem/x__blind/` "
    "(read `task.md` there first); write your deliverable to `/filesystem/x__blind/output/submission.zip`.\n\n"
    "Write a first COMPLETE version of `output/submission.zip` within your first ~100 steps.\n"
    "Write **`output/submission.zip`** containing exactly these five files: design_basis.md and calcs.pdf."
)


def test_ple_instruction_lists_only_the_absolute_deliverable():
  """D1 wind shakedown: `task.md` (an input in the named task dir) and the relative alias were listed."""
  tree = ["/filesystem/x__blind/task.md", "/filesystem/x__blind/templates/design_basis.md"]
  found = recon.deliverables(PLE_INSTRUCTION, tree, "/filesystem")
  assert "task.md" not in found
  assert "output/submission.zip" not in found
  assert found[0] == "/filesystem/x__blind/output/submission.zip"


# --- register-ID completeness (plan 07 Task 1) -------------------------------------------


def test_required_ids_from_list_items_and_table_first_cells():
  text = (
      "Respond to every review comment:\n"
      "- C-01: clarify the footing depth\n"
      "- **C-02** revise the anchor schedule\n"
      "1. C-03 add the missing section cut\n\n"
      "| ID | Requirement |\n|---|---|\n| R-1 | max drift 2% |\n| `R-2` | min cover 2 in |\n"
  )
  assert recon.required_ids(text) == ["C-01", "C-02", "C-03", "R-1", "R-2"]


def test_required_ids_ignore_prose_sheets_and_clauses():
  text = ("Revise sheets S-201 and S-202 per the review and cite NEC 310.16 and ACI318 where used.\n"
          "- Check the framing per ASCE7-16 and TWP-09.\n"
          "| File | Columns |\n|---|---|\n| `calc.csv` | S-301, A-12 |\n")
  assert recon.required_ids(text) == []


def test_required_ids_from_requirement_files(tmp_path):
  (tmp_path / "review").mkdir()
  (tmp_path / "review" / "requirements_matrix.csv").write_text(
      "req_id,requirement,source\nREQ-1,drift <= H/400,ASCE 7\nREQ-2,cover >= 2 in,ACI 318\n"
      "S-201,sheet listed as a requirement row,owner\n")
  (tmp_path / "review" / "notes.md").write_text("- N-1 not a requirement file\n")  # name does not qualify
  (tmp_path / "review" / "schedule.csv").write_text("item,comment_id\nX-1,C-9\n")  # header qualifies
  (tmp_path / "templates").mkdir()
  (tmp_path / "templates" / "constraint_register_template.csv").write_text("ID,Requirement\nEX-1,example\n")
  import openpyxl

  wb = openpyxl.Workbook()
  wb.active.append(["RFI No.", "Question"])
  wb.active.append(["RFI-031", "weather basis"])
  wb.active.append([None, None])
  wb.save(tmp_path / "review" / "rfi_log.xlsx")
  files = recon.requirement_files(str(tmp_path))
  names = sorted(os.path.basename(p) for _, p in files)
  assert names == ["requirements_matrix.csv", "rfi_log.xlsx", "schedule.csv"]
  ids = recon.required_ids("Do the work.", files)
  assert ids == ["REQ-1", "REQ-2", "S-201", "RFI-031", "X-1", "C-9"]


def test_normalize_id_matches_padding_and_dashes():
  assert recon.normalize_id("c-01") == recon.normalize_id("C1") == recon.normalize_id("C-1")
  assert recon.normalize_id("C-1.2a") != recon.normalize_id("C-1")


async def test_probe_sets_required_ids_from_instruction_and_mirror(tmp_path):
  class WS(_FakeWS):
    delay = 0

    async def mirror(self, max_mb):
      os.makedirs(os.path.join(self.root, "input"), exist_ok=True)
      with open(os.path.join(self.root, "input", "checklist.md"), "w", encoding="utf-8") as fh:
        fh.write("# Checklist\n- CK-1 title block sealed\n- CK-2 index updated\n")
      return True

  s = _session(TREE, None)
  s.instruction = INSTRUCTION + "\n- Q-1: answer the first question\n"
  b = await recon.probe(s, {}, llm=None, cfg=_cfg(tmp_path, docgraph=False), workspace=WS, ship=None)
  assert b.required_ids == ["Q-1", "CK-1", "CK-2"]
  assert "CK-2" in b.markdown()
  b = await recon.probe(s, {}, llm=None, cfg=_cfg(tmp_path / "off", docgraph=False, register_ids=False),
                        workspace=WS, ship=None)
  assert b.required_ids == []
