"""ablate.py: patched submission.yaml and guaranteed restore."""

import pytest

from tools import ablate


def test_ollama_model_tag_can_be_used_in_docker_mount_path():
  assert ablate.run_name("full", "openai-compatible/gemma4:26b", "date") == "stamp-full-gemma4-26b-date"

ORIG = '''name: stamp
model_api: google-cloud/gemini-4-neon
install: bash {src}/install.sh
env:
  STAMP_EFFORT_BUILD: "medium"
  OTHER: "keep"
'''


def test_patch_merges_env_and_model():
  out = ablate.patch_submission(ORIG, "google-cloud/gemini-4-hydrogen",
                                {"STAMP_PHASES": "baseline", "STAMP_EFFORT_BUILD": "high"})
  assert out.count("model_api:") == 1 and "model_api: google-cloud/gemini-4-hydrogen" in out
  assert 'STAMP_PHASES: "baseline"' in out and 'STAMP_EFFORT_BUILD: "high"' in out
  assert '"medium"' not in out and 'OTHER: "keep"' in out
  assert "name: stamp" in out and "install: bash {src}/install.sh" in out


def test_patch_rejects_non_stamp_and_placeholders():
  with pytest.raises(SystemExit):
    ablate.patch_submission(ORIG, "m", {"PORT": "1"})
  with pytest.raises(SystemExit):
    ablate.patch_submission(ORIG, "m", {"STAMP_X": "${HOME}"})


def test_restore_even_when_run_raises(tmp_path):
  sub = tmp_path / "submission.yaml"
  sub.write_text(ORIG)
  with pytest.raises(RuntimeError):
    with ablate.patched_submission(sub, "google-cloud/x", {"STAMP_PHASES": "full"}):
      assert "STAMP_PHASES" in sub.read_text()
      raise RuntimeError("boom")
  assert sub.read_text() == ORIG
  assert not list(tmp_path.glob("*.ablate-bak"))


def test_max_total_sec_flag_patches_budget_cap(capsys):
  rc = ablate.main(["--config", "full", "--model", "google-cloud/gemini-4-neon", "--max-total-sec", "3600",
                    "--dry-run", "--env", "/dev/null"])
  assert rc == 0
  assert 'STAMP_MAX_TOTAL_SEC: "3600"' in capsys.readouterr().out
