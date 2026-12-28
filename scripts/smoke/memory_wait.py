#!/usr/bin/env python3
"""
Smoke test for a local model server that runs out of memory: the turn waits
and sends the same request again until there is enough, unless the user turned
that off or stops it. Hosted models never wait.

Usage:
    python3 scripts/smoke/memory_wait.py build/gritcode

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
DATA = tempfile.mkdtemp(prefix="grit-memory-")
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
        time.sleep(0.1)
    return False


def launch(retry=1):
    pid = int(subprocess.check_output(
        [LAUNCHER, BIN, f"GRIT_MCP_PORT={PORT}", f"GRIT_FREE_MODEL_URL={fake}",
         f"GRIT_MEMORY_RETRY_SECONDS={retry}",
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


def stop(pid):
    os.kill(pid, 15)

    def gone():
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
            return False
        except OSError:
            return True
    return wait_for(gone)


def event(delta, finish=None):
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def step(n):
    return [event({"tool_calls": [{"index": 0, "id": f"s{n}", "type": "function",
            "function": {"name": "bash", "arguments": json.dumps(
                {"command": f"echo step-{n}-done"})}}]}), event({}, "tool_calls")]


def say(text):
    return [event({"content": text}, "stop")]


# What oMLX answers before it starts, and what it streams once it has.
REJECTED = (400, {"message": "oMLX prefill memory guard rejected this prompt: Prefill would "
                  "require ~61.41 GB peak but the prefill limit is 58.77 GB. To continue, free "
                  "system memory, or compact/reduce context. 466304 tokens.",
                  "code": "prefill_memory_exceeded"})
ABORTED = {"error": {"message": "oMLX memory guard: Request aborted during generation: process "
                     "memory limit exceeded", "code": "prefill_memory_aborted"}}
TOO_LARGE = (507, {"message": "Model 'big' (57 GB) doesn't fit."})
OLLAMA = (500, {"message": "model requires more system memory (57.1 GiB) than is available"})
LM_STUDIO = (400, {"message": "Model loading was stopped due to insufficient system resources."})
WAITS = "Gritcode waits and tries again"
AGAIN = "enough memory again"


def shown(g):
    """The whole text of the chat (getBlocks shortens long blocks)."""
    end = g._call("getGeometry")["blocks"][-1]
    g._call("setSelection", {"anchorBlock": 0, "anchorOff": 0, "caretBlock": end["index"],
                             "caretOff": end["visibleLen"]})
    return g._call("getSelection")["text"]


def turn(g, message, *replies):
    """Sends `message`; returns the chat requests it made."""
    before = len(Handler.bodies)
    Handler.script[:] = replies
    g.send(message)
    g.wait_idle(timeout=60, poll=0.1)
    Handler.script[:] = []
    return Handler.bodies[before:]


def waiting(g):
    return g.status()["waitingForMemory"]


def pick(g, label):
    g.set_model(g.preferences()["models"].index(label))


def fresh(g, label="Local: roomy"):
    g.new_thread(P)
    pick(g, label)
    return g.status()["threadId"]


P = os.path.join(DATA, "P")
os.makedirs(P)
os.makedirs(os.path.join(DATA, "gritcode"))
with open(os.path.join(DATA, "gritcode", "sessions.json"), "w") as f:
    json.dump({"sessions": [{"cwd": P, "lastUsed": "2026-12-19T10:00:00",
                             "title": "First thread"}],
               "lastActiveCwd": P}, f)
fake = serve(0.1)
root = fake.removesuffix("/chat/completions")
host = root.removeprefix("http://")
Handler.models["/local/v1/models"] = [
    {"id": "roomy", "model_type": "llm", "max_model_len": 1000000},
    {"id": "small", "model_type": "llm", "max_model_len": 60000}]
Handler.models["/mistral/models"] = [
    {"id": "mistral-5-flash", "max_context_length": 1000000,
     "capabilities": {"completion_chat": True, "function_calling": True}}]

pid, g = launch()
try:
    g.set_local_server(f"{host}/local/v1")
    check(wait_for(lambda: "Local: roomy" in g.preferences()["models"]), "the models are listed")
    check(g.preferences()["localMemoryWait"] is True, "waiting is on by default")

    print("-- each way to be out of memory")
    for name, reply in (("oMLX refuses", REJECTED), ("oMLX stops the reply", [ABORTED]),
                        ("the model doesn't fit", TOO_LARGE), ("Ollama", OLLAMA),
                        ("LM Studio", LM_STUDIO)):
        fresh(g)
        sent = turn(g, "hello", reply, say("fine now"))
        text = shown(g)
        check(len(sent) == 2 and sent[0] == sent[1], f"{name}: the same request goes out again")
        check(text.count(WAITS) == 1 and text.count(AGAIN) == 1 and "fine now" in text
              and "Stop waiting" in text and not waiting(g), "and the chat says so")

    print("-- in the middle of a turn")
    fresh(g)
    started = time.time()
    sent = turn(g, "do the work", step(1), step(2),
                [event({"reasoning_content": "Hm."}), event({"content": "Half a rep"}), ABORTED],
                REJECTED, REJECTED, step(3), say("all done"))
    took = time.time() - started
    text = shown(g)
    check(len(sent) == 7 and sent[2] == sent[3] == sent[4] == sent[5],
          f"nothing changes between the tries ({len(sent)} requests)")
    check(took > 6, f"the tries get further apart ({took:.1f} s)")
    check(text.count(WAITS) == 1 and "will start over" in text, "one notice for the whole wait")
    last = json.dumps(sent[-1]["messages"])
    check(all(last.count(f'"step-{n}-done') == 1 for n in (1, 2, 3)) and "Half a rep" not in last,
          "the steps are kept, the broken reply is not")
    call = step(4)[:1]  # no finish_reason: it may not be whole
    sent = turn(g, "one more", call + [ABORTED], step(5), say("ok"))
    last = json.dumps(sent[-1]["messages"])
    check(len(sent) == 3 and "step-4-done" not in last and "step-5-done" in last,
          "a call in a broken reply doesn't run")

    print("-- while it waits")
    first = fresh(g)
    Handler.script[:] = [REJECTED] * 100
    g.send("a long wait")
    check(wait_for(lambda: waiting(g)), "the status says so")
    folder = os.path.join(DATA, "gritcode", "sessions")
    check(wait_for(lambda: "a long wait" in open(os.path.join(folder, first + ".json")).read()
                   if os.path.exists(os.path.join(folder, first + ".json")) else False),
          "the thread is saved")
    Handler.script[:] = []
    g.cancel()
    g.wait_idle(timeout=10, poll=0.1)
    count = len(Handler.bodies)
    time.sleep(3)
    check(len(Handler.bodies) == count and "Cancelled." in shown(g), "stopping ends it for good")
    sent = turn(g, "and now?")
    check(len(sent) == 1 and "ok" in shown(g), "and the next message works")

    second = fresh(g)
    Handler.script[:] = [REJECTED, REJECTED, REJECTED]
    g.send("in the background")
    wait_for(lambda: waiting(g))
    g.select_thread(first)
    check(not waiting(g), "another thread isn't waiting")
    g.select_thread(second)
    check(WAITS in shown(g), "back in the thread, its notice is still there")
    g.select_thread(first)
    check(wait_for(lambda: not any(t["running"] for t in g.list_threads()["threads"])),
          "it goes on in the background")
    g.select_thread(second)
    check(AGAIN in shown(g), "and says so")

    print("-- a subagent")
    fresh(g)
    task = [event({"tool_calls": [{"index": 0, "id": "t1", "type": "function", "function": {
        "name": "task", "arguments": json.dumps({"description": "look", "prompt": "look"})}}]}),
        event({}, "tool_calls")]
    sent = turn(g, "delegate", task, REJECTED, say("report-from-below"), say("thanks"))
    check(len(sent) == 4 and "report-from-below" in json.dumps(sent[-1]["messages"]),
          "waits like any thread")
    Handler.script[:] = [task] + [REJECTED] * 100
    g.send("delegate again")
    time.sleep(2.5)
    Handler.script[:] = []
    g.cancel()
    g.wait_idle(timeout=10, poll=0.1)
    check(not g.status()["streaming"] and "Cancelled." in shown(g),
          "stopping its parent stops it too")

    print("-- while a long conversation is summarized")
    for name, reply in (("refused", REJECTED),
                        ("stopped", [event({"content": "Half a summ"}), ABORTED])):
        fresh(g, "Local: small")
        Handler.summary_script[:] = [reply, reply]
        for _ in range(4):
            turn(g, "x" * 40000)
        text = shown(g)
        left = len(Handler.summary_script)
        Handler.summary_script[:] = []
        sent = json.dumps(turn(g, "still there?")[-1]["messages"])
        check(left == 0 and "Fake summary." in sent and "Half a summ" not in sent
              and "summary failed" not in text and text.count(WAITS) == 1
              and text.count("Compacting context") == 1,
              f"{name}: the older messages get their summary")
    fresh(g, "Local: small")
    Handler.summary_script[:] = [REJECTED] * 100
    for _ in range(4):
        g.send("x" * 40000)
        if wait_for(lambda: waiting(g) or not g.status()["streaming"]) and waiting(g):
            break
    check(waiting(g), "it waits for the summary,")
    g.cancel()
    g.wait_idle(timeout=10, poll=0.1)
    Handler.summary_script[:] = []
    sent = json.dumps(turn(g, "z")[-1]["messages"])
    check("Fake summary." in sent and '"z"' in sent, "stopped there, the next message summarizes")

    print("-- errors that aren't about memory")
    fresh(g)
    dropped = {"error": {"message": "Unparseable call: echo 'out of memory'",
                         "code": "invalid_tool_call"}}
    sent = turn(g, "a", [dropped], say("ok"))
    check(len(sent) == 2 and WAITS not in shown(g), "a dropped tool call is redone at once")
    sent = turn(g, "b", 500)
    check(len(sent) == 1 and WAITS not in shown(g), "a failing server isn't asked again")
    for name in ("Mistral 5 Flash",
                 next(m for m in g.preferences()["models"] if m.startswith("DeepSeek"))):
        fresh(g, name)
        for reply in (TOO_LARGE, [ABORTED]):
            sent = turn(g, "c", reply)
            check(len(sent) == 1 and WAITS not in shown(g), f"{name} never waits")

    print("-- turned off")
    g.set_local_memory_wait(False)
    fresh(g)
    sent = turn(g, "work", step(6), REJECTED)
    text = shown(g)
    check(len(sent) == 2 and WAITS not in text and "prefill memory guard" in text
          and "finished steps are kept" in text, "the error ends the turn")
    check("step-6-done" in json.dumps(turn(g, "continue")[0]["messages"]), "with its steps kept")
    sent = turn(g, "again", [ABORTED])
    check(len(sent) == 1 and "aborted during generation" in shown(g), "also inside a reply")
    time.sleep(1)
    stop(pid)
    pid, g = launch(retry=60)
    check(g.preferences()["localMemoryWait"] is False, "and it stays off after a restart")
    g.set_local_memory_wait(True)

    print("-- quitting during a wait")
    wait_for(lambda: "Local: roomy" in g.preferences()["models"])
    fresh(g)
    Handler.script[:] = [REJECTED] * 100
    g.send("never mind")
    check(wait_for(lambda: waiting(g)), "it waits")
    check(stop(pid), "the app still quits")
    pid = None
finally:
    if pid:
        os.kill(pid, 15)

print(f"{failures} failure(s); data in {DATA}" if failures else "all ok")
if not failures:
    shutil.rmtree(DATA, ignore_errors=True)
sys.exit(1 if failures else 0)
