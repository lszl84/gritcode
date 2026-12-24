#!/usr/bin/env python3
"""
Smoke test for a second instance started with --new-thread=DIR (what New
Window does on macOS): it opens a new thread, not the one already open in the
first instance, and neither depends on the other.

Usage:
    python3 scripts/smoke/new_window.py build/gritcode

Runs the app only through ~/.local/share/grit-dev/run-hidden.sh, against the
local fake model (fake_model.py). The menu items themselves are not covered.
"""

import json
import os
import random
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from grit import Grit  # noqa: E402
from fake_model import serve  # noqa: E402

LAUNCHER = os.path.expanduser("~/.local/share/grit-dev/run-hidden.sh")
BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/gritcode")
DATA = os.path.realpath(tempfile.mkdtemp(prefix="grit-window-"))
PORT = int(os.environ.get("GRIT_MCP_PORT") or random.randint(19000, 19090))
SESSIONS = os.path.join(DATA, "gritcode", "sessions")
A = "00000000000000a1"
failures = 0
pids = []


def check(cond, what):
    global failures
    print(("ok    " if cond else "FAIL  ") + what)
    failures += not cond


def launch(port, *args):
    exe = BIN
    if args:  # the launcher takes no arguments for the app
        exe = os.path.join(DATA, f"start-{port}.sh")
        with open(exe, "w") as f:
            f.write("#!/bin/sh\nexec " + shlex.join([BIN, *args]) + "\n")
        os.chmod(exe, 0o755)
    pids.append(int(subprocess.check_output(
        [LAUNCHER, exe, f"GRIT_MCP_PORT={port}", f"GRIT_FREE_MODEL_URL={fake}"],
        env=dict(os.environ, GRIT_TEST_DATA=DATA), stderr=subprocess.DEVNULL)))
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            break
        except OSError:
            time.sleep(0.2)
    return Grit(port=port)


def active(g):
    r = g.list_threads()
    return next(t for t in r["threads"] if t["id"] == r["activeId"])


def turn(g, text):
    g.send(text)
    g.wait_idle(timeout=30, poll=0.2)
    time.sleep(1)  # the save runs on a worker after the turn


def saved(tid):
    try:
        with open(os.path.join(SESSIONS, tid + ".json")) as f:
            return f.read()
    except OSError:
        return ""


P, Q = os.path.join(DATA, "P with space \u00e9"), os.path.join(DATA, "Q")
for d in (P, Q, SESSIONS):
    os.makedirs(d)
with open(os.path.join(SESSIONS, A + ".json"), "w") as f:
    json.dump({"id": A, "cwd": P, "lastUsed": "2026-10-19T10:00:00", "title": "First",
               "messages": [{"role": "system", "content": "sys"},
                            {"role": "user", "content": "hello from A"},
                            {"role": "assistant", "content": "noted"}]}, f)
fake = serve(0.2)

try:
    one = launch(PORT)
    check(active(one)["id"] == A, "the first instance opens the last thread")
    two = launch(PORT + 1, "--new-thread=" + P)
    t = active(two)
    check(t["id"] != A and t["cwd"] == P, "the second opens a new thread in the given folder")
    check(not [m for m in two.conversation() if m["role"] == "user"], "it is empty")
    check(not saved(t["id"]), "and not saved while unused")
    turn(two, "from the second")
    turn(one, "from the first")
    check("from the second" in saved(t["id"]) and "from the first" not in saved(t["id"]),
          "the second saves to its own thread")
    check("hello from A" in saved(A) and "from the first" in saved(A)
          and "from the second" not in saved(A), "the first keeps its own")
    os.kill(pids.pop(0), 9)
    time.sleep(0.5)
    turn(two, "still here")
    check("still here" in saved(t["id"]), "the second works on after the first is killed")
    three = launch(PORT + 2, "--new-thread=" + os.path.join(DATA, "gone"))
    check(active(three)["cwd"] == P, "a folder that is gone falls back to the last thread")
finally:
    for pid in pids:
        os.kill(pid, 15)

print(f"{failures} failure(s); data in {DATA}" if failures else "all ok")
if not failures:
    shutil.rmtree(DATA, ignore_errors=True)
sys.exit(1 if failures else 0)
