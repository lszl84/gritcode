#!/usr/bin/env python3
"""
Smoke test for context compaction in the middle of a tool loop, on a hosted
model: the summary reaches the model, and no tool result is sent without the
call it answers (hosted APIs refuse that).

Usage:
    python3 scripts/smoke/compaction.py build/gritcode

Runs the app only through ~/.local/share/grit-dev/run-hidden.sh, with every
provider pointed at a local fake (fake_model.py).
"""

import json
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from grit import Grit  # noqa: E402
from fake_model import Handler, serve  # noqa: E402

LAUNCHER = os.path.expanduser("~/.local/share/grit-dev/run-hidden.sh")
BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/gritcode")
DATA = tempfile.mkdtemp(prefix="grit-compact-")
PORT = int(os.environ.get("GRIT_MCP_PORT") or random.randint(18900, 18999))
failures = 0


def check(cond, what):
    global failures
    print(("ok    " if cond else "FAIL  ") + what)
    failures += not cond


def wait_for(cond, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.2)
    return False


def launch():
    pid = int(subprocess.check_output(
        [LAUNCHER, BIN, f"GRIT_MCP_PORT={PORT}", f"GRIT_FREE_MODEL_URL={fake}",
         f"GRIT_MISTRAL_URL={root}/mistral", "GRIT_MISTRAL_API_KEY=smoke-test-key",
         f"GRIT_DEEPSEEK_URL={root}/deepseek", "GRIT_DEEPSEEK_API_KEY=smoke-test-key"],
        env=dict(os.environ, GRIT_TEST_DATA=DATA), stderr=subprocess.DEVNULL))
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
            break
        except OSError:
            time.sleep(0.2)
    return pid, Grit(port=PORT)


def turn(g, message):
    """Sends `message`; returns the requests it made, with "path" and "auth"."""
    before = len(Handler.bodies)
    g.send(message)
    g.wait_idle(timeout=90, poll=0.2)
    return [dict(b, path=p, auth=a) for b, p, a in
            zip(Handler.bodies[before:], Handler.paths[before:], Handler.auths[before:])]


def tools(*calls):
    return "Call these tools now: " + json.dumps(calls)


P = os.path.join(DATA, "P")
os.makedirs(P)
os.makedirs(os.path.join(DATA, "gritcode"))
with open(os.path.join(DATA, "gritcode", "sessions.json"), "w") as f:
    json.dump({"sessions": [{"cwd": P, "lastUsed": "2026-12-19T10:00:00",
                             "title": "First thread"}],
               "lastActiveCwd": P}, f)
fake = serve(0.2)
root = fake.removesuffix("/chat/completions")
# A small window, so a few tool results fill it.
Handler.models["/mistral/models"] = [
    {"id": "mistral-5-flash", "max_context_length": 40000,
     "capabilities": {"completion_chat": True, "function_calling": True}}]
BIG = ["bash", {"command": "head -c 24000 /dev/zero | tr '\\0' 'a'"}]


def compacted(g, what, message):
    """Runs a turn that compacts before its last request; checks that one."""
    print("-- " + what)
    sent = turn(g, message)
    chat = [b for b in sent if b.get("tools")]
    check(len(sent) > len(chat), "the older part is summarized")
    last = chat[-1]["messages"]
    roles = [m["role"] for m in last]
    check(sum("Fake summary." in json.dumps(m) for m in last) == 1
          and "Fake summary." in json.dumps(last[1]) and roles[1] == "user",
          f"the summary follows the system prompt as a user turn ({roles})")
    called, orphans = set(), 0
    for m in last:
        called |= {tc["id"] for tc in m.get("tool_calls") or []}
        orphans += m["role"] == "tool" and m["tool_call_id"] not in called
    check(not orphans, f"every tool result comes with its call ({orphans} without)")
    return last


pid, g = launch()
try:
    check(wait_for(lambda: "/mistral/models" in Handler.gets), "the model list is fetched")
    time.sleep(0.5)
    g.set_model(g.preferences()["models"].index("Mistral 5 Flash"))
    turn(g, "hello")
    last = compacted(g, "the kept part starts with a tool call",
                     "x " * 9000 + tools(BIG, BIG))
    check([m["role"] for m in last] == ["system", "user", "assistant", "tool", "tool"],
          "the call and its results are kept")
    g.new_thread(P)
    turn(g, "hello")
    last = compacted(g, "the budget runs out among the results", tools(BIG, BIG, BIG))
    check([m["role"] for m in last].count("tool") == 3, "all the results are kept")
    g.new_thread(P)
    turn(g, "hello")
    last = compacted(g, "too many results to keep", tools(*[BIG] * 5))
    check("tool" not in [m["role"] for m in last], "they are left to the summary")
finally:
    os.kill(pid, 15)

print(f"{failures} failure(s); data in {DATA}" if failures else "all ok")
if not failures:
    shutil.rmtree(DATA, ignore_errors=True)
sys.exit(1 if failures else 0)
