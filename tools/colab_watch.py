"""Prints one line per event worth acting on during a Colab evaluation, and exits when it ends.

    python tools/colab_watch.py LOG     # LOG: output of `colab_client.py run`, followed by a line "eval rc N"

Read-only: polls the model server's /status and looks for the harness's own files in its container.
"""
import json, os, pathlib, subprocess, sys, time
ROOT = pathlib.Path(__file__).resolve().parent.parent
os.chdir(ROOT); sys.path.insert(0, str(ROOT))
from tools.colab_server import http_json
DONE = sys.argv[1]
st = json.load(open(os.environ.get("STAMP_STATE") or ".colab.json")); auth = {"Authorization": "Bearer " + st["key"]}
def say(*a): print(time.strftime("%H:%M"), *a, flush=True)
def sh(*c):
    r = subprocess.run(c, capture_output=True, text=True, timeout=60); return r.stdout if r.returncode == 0 else ""
seen, errors, down, last, stalled = set(), 0, 0, 0.0, False
while True:
    if os.path.exists(DONE) and "eval rc" in open(DONE).read():
        say("EVAL ENDED"); print(open(DONE).read()[-1500:], flush=True); break
    try:
        s = http_json(st["url"] + "/status", None, auth, 20)[1]; down = 0
    except OSError as e:
        down += 1; s = None
        if down in (3, 15): say("SERVER UNREACHABLE", down, "checks:", e)
    if s:
        t = s["totals"]
        if t.get("errors", 0) > errors:
            bad = [r for r in s["recent"] if r.get("status") != 200][-2:]; say("REQUEST ERRORS", t["errors"], json.dumps(bad)[:500], "RAM free", (s.get("ram") or {}).get("free_mib"), "MiB")
            errors = t["errors"]
        q = max([a["silent"] for a in s["active"]] or [0])
        if q > 300 and not stalled: say("STALL: no output for", q, "s")
        stalled = q > 300
        if s["restarts"] and str(s["restarts"]) not in seen: seen.add(str(s["restarts"])); say("RESTARTS", s["restarts"])
        if time.time() - last > 600:
            last = time.time(); say(f"{t.get('requests',0)} requests, read {t.get('prompt',0)//1000}k (cached {t.get('cached',0)//1000}k), wrote {t.get('output',0)//1000}k, up {s['uptime_min']:.0f} min, idle {s['idle_min']}, RAM free {(s.get('ram') or {}).get('free_mib')} MiB")
    try:
        c = [n for n in sh("docker", "ps", "--format", "{{.Names}}").split() if n.startswith("plebench-serve")]
        if c:
            for f in sh("docker", "exec", c[0], "sh", "-c", "find /tmp/stamp/out -name plan.md -o -name gaps.md -o -name ledger.json").split():
                k = os.path.basename(f)
                if k not in seen: seen.add(k); say("PHASE:", {"plan.md": "plan finished", "gaps.md": "first verification finished", "ledger.json": "constraints recorded"}[k])
        elif "serve" in seen and "gone" not in seen: seen.add("gone"); say("PHASE: harness finished; grading")
        if c: seen.add("serve")
    except subprocess.TimeoutExpired: pass
    time.sleep(30)
