"""Writes `tools/colab_ollama_server.ipynb`, with `tools/colab_server.py` embedded so the notebook is self-contained.

Usage: python tools/build_colab_notebook.py [--check]
"""

from __future__ import annotations

import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
NOTEBOOK = HERE / "colab_ollama_server.ipynb"

INTRO = """# STAMP dev evaluation: model server on a Colab GPU

Colab runs the model. Your Mac runs Docker, the harness and the grader, and talks to this notebook over HTTPS.

**Before you start the GPU** (Mac, repo root). This finds problems while they are still free:

```sh
.venv/bin/python tools/colab_client.py prep --tasks roof-deck-design
```

**Then, here**

1. *Runtime > Change runtime type*: pick a GPU (T4 is enough to start).
2. Recommended: click the **key icon** on the left and add a secret `NGROK_AUTHTOKEN` (free at ngrok.com) with *Notebook access* on. The address then survives a tunnel restart. Never paste a token into a cell.
3. *Runtime > Run all*. After about 5 to 10 minutes step 4 prints two commands for the Mac. Every step tests itself and stops with a message saying what to do.
4. Leave this tab open. Step 5 prints a line a minute and **releases the GPU by itself** when nothing has used it for a while.

Colab does not guarantee GPUs or session length, and its [FAQ](https://research.google.com/colaboratory/faq.html) restricts some uses of free runtimes, including web services unrelated to interactive work in Colab. It can end a session without warning. Check that you are comfortable with that, and run one task at a time so that little is lost.
"""

SETTINGS = '''#@title 1. Settings (the defaults are fine)
MODEL = "auto"  #@param ["auto", "gemma4:12b-it-qat", "gemma4:12b", "gemma4:e4b-it-qat", "gemma4:26b", "gemma4:31b"] {allow-input: true}
MIN_CONTEXT = 49152  #@param {type: "integer"}
TUNNEL = "auto"  #@param ["auto", "ngrok", "cloudflare"]
#@markdown Release the GPU after this many minutes without a request (0 = never):
IDLE_MINUTES = 25  #@param {type: "number"}
#@markdown The same, while waiting for the first request (the Mac builds its images first):
FIRST_REQUEST_MINUTES = 45  #@param {type: "number"}
#@markdown Copy the logs to Google Drive at the end (asks for access now):
LOGS_TO_DRIVE = False  #@param {type: "boolean"}

if LOGS_TO_DRIVE:
    from google.colab import drive
    drive.mount("/content/drive")
'''

STEPS = [
    ('''#@title 2. Check the runtime and install (about 1 minute)
import importlib, sys
sys.path.insert(0, "/content")
import stamp_server
if "srv" in globals():  # running the notebook again: let go of the old processes first
    for p in (srv.tunnel, srv.ollama):
        if p is not None and p.poll() is None:
            p.terminate()
    if srv.gateway is not None:
        srv.gateway.shutdown(); srv.gateway.server_close()
importlib.reload(stamp_server)
srv = stamp_server.Server(stamp_server.Settings(
    model=MODEL, min_context=MIN_CONTEXT, tunnel=TUNNEL, idle_minutes=IDLE_MINUTES,
    first_request_minutes=FIRST_REQUEST_MINUTES, ngrok_token=stamp_server.secret("NGROK_AUTHTOKEN"),
    drive_dir="/content/drive/MyDrive/stamp_logs" if LOGS_TO_DRIVE else ""))
srv.preflight()
srv.install()
'''),
    ('''#@title 3. Load the model and test it (about 3 to 8 minutes)
#@markdown Picks the best model and the largest context that fit fully on the GPU, then tries a tool call, an image and a long prompt.
srv.start()
'''),
    ('''#@title 4. Open the tunnel and print the commands for the Mac
srv.open_tunnel()
'''),
    ('''#@title 5. Watch (leave this running)
#@markdown Restarts what dies and releases the GPU when idle. From the Mac: `python tools/colab_client.py status`.
srv.monitor()
'''),
]

AFTER = """### Finished?

Run the next cell to give the GPU back at once instead of waiting for the idle limit. To only look at the logs, stop step 5 (the server stays up) and run `print("\\n".join(srv.tail("requests", 20)))`.
"""

RELEASE = '''#@title Release the GPU now
RELEASE = False  #@param {type: "boolean"}
if RELEASE:
    srv.release()
else:
    print("Tick RELEASE and run this cell to give the GPU back.")
'''


def _cell(kind: str, n: int, text: str) -> dict:
  cell = {"cell_type": kind, "id": f"stamp-{n}", "metadata": {}, "source": text.splitlines(keepends=True)}
  if kind == "code":
    cell["metadata"] = {"cellView": "form"}
    cell |= {"execution_count": None, "outputs": []}
  return cell


def build() -> str:
  module = "%%writefile /content/stamp_server.py\n" + (HERE / "colab_server.py").read_text(encoding="utf-8")
  cells = [("markdown", INTRO), ("code", SETTINGS), ("code", module), *(("code", s) for s in STEPS), ("markdown", AFTER),
           ("code", RELEASE)]
  return json.dumps({
      "cells": [_cell(kind, n, text) for n, (kind, text) in enumerate(cells)],
      "metadata": {"accelerator": "GPU", "colab": {"gpuType": "T4", "provenance": [], "toc_visible": True},
                   "kernelspec": {"display_name": "Python 3", "name": "python3"}, "language_info": {"name": "python"}},
      "nbformat": 4, "nbformat_minor": 5}, indent=1, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
  if "--check" in argv:
    current = NOTEBOOK.is_file() and NOTEBOOK.read_text(encoding="utf-8") == build()
    print("up to date" if current else "stale: run python tools/build_colab_notebook.py")
    return 0 if current else 1
  NOTEBOOK.write_text(build(), encoding="utf-8")
  print(f"wrote {NOTEBOOK}")
  return 0


if __name__ == "__main__":
  raise SystemExit(main(sys.argv[1:]))
