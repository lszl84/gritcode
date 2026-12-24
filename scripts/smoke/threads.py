#!/usr/bin/env python3
"""
Smoke test for threads: drives a hidden gritcode over the control API.

Usage:
    python3 scripts/smoke/threads.py [--live] build/gritcode

Runs the app only through ~/.local/share/grit-dev/run-hidden.sh (invisible
Xvfb, temp HOME and data dir). Turns use the free model (Kilo Free), pointed
at a local fake (fake_model.py) unless --live: the real one is flaky, so a
live run can fail on model errors rather than on gritcode.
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..")]
from fake_model import Handler, serve  # noqa: E402
from grit import Grit  # noqa: E402

LAUNCHER = os.path.expanduser("~/.local/share/grit-dev/run-hidden.sh")
LIVE = "--live" in sys.argv
ARGS = [a for a in sys.argv[1:] if a != "--live"]
BIN = os.path.abspath(ARGS[0] if ARGS else "build/gritcode")
MODEL_ENV = [] if LIVE else [f"GRIT_FREE_MODEL_URL={serve()}"]
DATA = os.path.realpath(tempfile.mkdtemp(prefix="grit-threads-"))  # as pwd prints it
PORT = int(os.environ.get("GRIT_MCP_PORT") or random.randint(18800, 18899))
INDEX = os.path.join(DATA, "gritcode", "sessions.json")
SESSIONS = os.path.join(DATA, "gritcode", "sessions")
failures = 0


def launch():
    env = dict(os.environ, GRIT_TEST_DATA=DATA)
    out = subprocess.check_output([LAUNCHER, BIN, f"GRIT_MCP_PORT={PORT}", *MODEL_ENV],
                                  env=env, stderr=subprocess.DEVNULL)
    # Wait for this instance's own port before sending anything.
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
            return int(out), Grit(port=PORT)
        except OSError:
            time.sleep(0.2)
    sys.exit("gritcode did not start")


def stop(pid):
    os.kill(pid, 15)
    for _ in range(100):
        try:
            os.kill(pid, 0)
            time.sleep(0.1)
        except ProcessLookupError:
            return


def check(cond, what):
    global failures
    print(("ok    " if cond else "FAIL  ") + what)
    failures += not cond


def threads(g):
    return {t["id"]: t for t in g.list_threads()["threads"]}


def wait_idle(g, timeout=240):
    end = time.time() + timeout
    while time.time() < end:
        if not any(t["running"] for t in threads(g).values()):
            return True
        time.sleep(1)
    return False


def history(g, thread_id):
    g.select_thread(thread_id)
    return json.dumps(g.conversation())


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def bash(cmd):
    return f"Call the bash tool now with exactly this command: {cmd}"


A, B = os.path.join(DATA, "A"), os.path.join(DATA, "B")
os.makedirs(A)
os.makedirs(B)
subprocess.run(["git", "init", "-q", B], check=True)  # B's threads share a git checkout
pid, g = launch()
g.set_model(0)

print("-- two threads in different folders at once")
a = g.switch_session(A)["threadId"]
g.send(bash("sleep 3; pwd > ran_here.txt; echo marker-A"))
b = g.switch_session(B)["threadId"]
g.send(bash("sleep 3; pwd > ran_here.txt; echo marker-B"))
now = threads(g)
check(now[a]["running"] and now[b]["running"], "both threads run at the same time")
check(wait_idle(g), "both turns finished")
check(read(os.path.join(A, "ran_here.txt")) == A, "A's bash ran in A")
check(read(os.path.join(B, "ran_here.txt")) == B, "B's bash ran in B")
ha, hb = history(g, a), history(g, b)
check("marker-A" in ha and "marker-B" not in ha, "A's history has only A's messages")
check("marker-B" in hb and "marker-A" not in hb, "B's history has only B's messages")

print("-- two threads in the same folder")
g.select_thread(b)
g.send(bash("sleep 6; date +%s.%N > first_done"))
time.sleep(1)
b2 = g.new_thread(B)["threadId"]
g.send(bash("date +%s.%N > second_start"))
now = threads(g)
check(now[b]["running"] and now[b2]["running"], "both threads run at once")
check(not any("Also working in" in blk["preview"] for blk in g.blocks()),
      "the chat doesn't show the note")


def request_with(text):
    end = time.time() + 10
    while time.time() < end:
        found = [m for m in Handler.requests if text in json.dumps(m[-1])]
        if found:
            return found[0]
        time.sleep(0.2)
    return None


if not LIVE:
    sent = request_with("second_start")
    check(sent is not None and f"[gritcode: Also working in {B} right now:" in sent[-1]["content"],
          "the model is told the first thread is working there")
    check(sent is not None and "git worktree add -b" in sent[0]["content"],
          "the system prompt of a thread in a git repo says when to use a worktree")
    end = time.time() + 30
    while time.time() < end and threads(g)[b2]["running"]:
        time.sleep(0.2)
    g.send("again-marker")  # the first thread is still running: nothing new
    sent = request_with("again-marker")
    check(sent is not None and "[gritcode:" not in sent[-1]["content"], "an unchanged note isn't repeated")
check(wait_idle(g), "both turns finished")
first, second = read(os.path.join(B, "first_done")), read(os.path.join(B, "second_start"))
check(bool(first and second) and float(second) < float(first),
      "the second ran while the first was still going")
if not LIVE:
    g.send("later-marker")
    sent = request_with("later-marker")
    check(sent is not None and f"[gritcode: No other thread is working in {B} now.]"
          in sent[-1]["content"], "the model is told when the other thread stopped")
    check(wait_idle(g), "that turn finished")

print("-- opening a folder")
g.switch_session(A)
latest = max((t for t in threads(g).values() if t["cwd"] == B), key=lambda t: t["lastUsed"])
check(g.switch_session(B).get("threadId") == latest["id"], "it shows the folder's most recent thread")

if not LIVE:
    print("-- SSE framing")
    g.select_thread(a)
    for marker in ("SSE-CRLF", "SSE-UNTERMINATED"):
        g.send(f"{marker} " + bash(f"echo {marker} > framing.txt"))
        check(wait_idle(g), f"[{marker}] the turn finished")
        check(read(os.path.join(A, "framing.txt")) == marker, f"[{marker}] the bash call ran")
        last = g.conversation()[-1]
        check(last["role"] == "assistant" and last["content"].startswith("Results:"),
              f"[{marker}] the reply after it arrived")

x = None
if not LIVE:
    print("-- a turn that fails in the background")
    x = g.new_thread(B)["threadId"]
    g.send("FAIL-500 remember this prompt")  # the fake answers 500 after its delay
    g.select_thread(b)  # so it fails while another thread is shown
    end = time.time() + 60
    while time.time() < end and threads(g)[x]["running"]:
        time.sleep(0.5)
    now = threads(g)
    check(now[x]["failed"] and not now[x]["running"], "it failed in the background")
    g.select_thread(x)
    check(any("scripted failure" in blk["preview"] for blk in g.blocks()),
          "its notice shows when viewed")
    check(g.status()["input"] == "FAIL-500 remember this prompt", "its prompt is back in the input")
    check(not threads(g)[x]["failed"], "it is no longer marked as failed")

print("-- restart")
stop(pid)
pid, g = launch()
now = threads(g)
check({a, b, b2} | ({x} if x else set()) <= now.keys(), "threads restored")
check(g.status()["threadId"] == (x or latest["id"]), "last active thread restored")

check(now[b2]["title"].startswith("Call the bash tool"), "titles restored")

print("-- index rewritten by 0.5.x (no threads array)")
stop(pid)
with open(INDEX) as f:
    index = json.load(f)
old = {"sessions": [{k: e[k] for k in ("id", "cwd", "lastUsed")} for e in index["sessions"]],
       "lastActiveCwd": index["lastActiveCwd"]}
with open(INDEX, "w") as f:
    json.dump(old, f, indent=2)
with open(INDEX, "rb") as f:
    before = f.read()
pid, g = launch()
now = threads(g)
check(b2 in now and now[b2]["cwd"] == B, "threads missing from the index are listed again")
check(g.status()["threadId"] == b, "opens the last folder's first thread")
with open(INDEX, "rb") as f:
    check(f.read() == before, "index not rewritten at startup")

print("-- old-format data (one session per folder)")
stop(pid)
first_ids = {e["id"] for e in old["sessions"]}
for name in os.listdir(SESSIONS):
    if name.removesuffix(".json") not in first_ids:
        os.remove(os.path.join(SESSIONS, name))
pid, g = launch()
check(threads(g).keys() == first_ids, "each folder's session is its first thread")
check(g.status()["historyLen"] > 1, "its history loaded")
with open(INDEX, "rb") as f:
    check(f.read() == before, "nothing rewritten")
stop(pid)

print(f"{failures} failure(s); data in {DATA}" if failures else "all ok")
if not failures:
    shutil.rmtree(DATA, ignore_errors=True)
sys.exit(1 if failures else 0)
