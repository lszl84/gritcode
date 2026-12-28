#!/usr/bin/env python3
"""
Smoke test for very long lines in the chat: they don't freeze the app, and
they still wrap, hit-test and select.

Usage:
    python3 scripts/smoke/long_line.py build/gritcode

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
DATA = tempfile.mkdtemp(prefix="grit-long-")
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
LONG = "x\u00e9" * 30000


def slowest_reply(g, seconds=4):
    """How long the GUI thread takes to answer, at worst, in that time."""
    worst, end = 0, time.time() + seconds
    while time.time() < end:
        t = time.time()
        g.status()
        worst = max(worst, time.time() - t)
        time.sleep(0.05)
    return worst


def show(g, message):
    """Sends it; returns its block's index and geometry."""
    turn(g, message)
    i = [i for i, b in enumerate(g.blocks()) if b["type"] == "user"][-1]
    return i, next(b for b in g._call("getGeometry")["blocks"] if b["index"] == i)


pid, g = launch()
try:
    print("-- wrapping")
    for name, text in [("an unbroken line", "x\u00e9" * 2000),
                       ("a line of words", "some words " * 400)]:
        i, box = show(g, text)
        print(f"      {name}: height {box['height']}")
        check(box["height"] > 200, f"{name} wraps")

    print("-- a 60,000-character line")
    g.set_model(0)
    g.send(LONG + " " + tools(["bash", {"command": "echo " + LONG[:20000]}]))
    worst = slowest_reply(g)
    check(worst < 2, f"the app keeps answering (slowest reply {worst:.2f} s)")
    g.wait_idle(timeout=30, poll=0.2)
    i = [i for i, b in enumerate(g.blocks()) if b["type"] == "user"][-1]
    box = next(b for b in g._call("getGeometry")["blocks"] if b["index"] == i)
    offsets = [g._call("hitTest", {"x": 300, "y": box["yTop"] + box["height"] * k // 10})
               for k in range(1, 10)]
    offs = [o["offset"] for o in offsets]
    check(all(o["block"] == i for o in offsets) and offs == sorted(set(offs))
          and offs[4] > 20000, f"a click finds its place in it ({offs})")
    g._call("setSelection", {"anchorBlock": i, "anchorOff": 100, "caretBlock": i,
                             "caretOff": 50100})
    check(g._call("getSelection")["text"].replace("\n", "") == LONG[100:50100],
          "selecting across it gives its text")

    print("-- very long text while a turn runs")
    # Drawing all of it on every frame of the thinking animation left GTK no
    # time for anything else, so the reply never came in.
    big = ["bash", {"command": "head -c 24000 /dev/zero | tr '\\0' a"}]
    for what, message in (("ten long outputs repeated in a reply", tools(*[big] * 10)),
                          ("the turn after it", tools(big, big)),
                          ("a 400 KB prompt", "z" * 400000)):
        g.send(message)
        worst = slowest_reply(g)
        check(worst < 1, f"{what}: the app keeps answering (slowest reply {worst:.2f} s)")
        g.wait_idle(timeout=30, poll=0.2)
    i = [i for i, b in enumerate(g.blocks()) if b["type"] == "user"][-1]
    box = next(b for b in g._call("getGeometry")["blocks"] if b["index"] == i)
    check(box["height"] > 10000, f"the prompt wraps (height {box['height']})")
finally:
    os.kill(pid, 15)

print(f"{failures} failure(s); data in {DATA}" if failures else "all ok")
if not failures:
    shutil.rmtree(DATA, ignore_errors=True)
sys.exit(1 if failures else 0)
