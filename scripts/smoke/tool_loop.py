#!/usr/bin/env python3
"""
Smoke test for long tool loops on a local model: a step that comes back empty
or as an invalid tool call is redone instead of ending the turn, and requests
only ever add to what was sent before, so the server can reuse what it has
read (its prefix cache).

Usage:
    python3 scripts/smoke/tool_loop.py build/gritcode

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
DATA = tempfile.mkdtemp(prefix="grit-loop-")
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


def stop(pid):
    """Ends the app and waits until its port is free again."""
    time.sleep(1)  # the last turn is saved in the background
    os.kill(pid, 15)

    def gone():
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
            return False
        except OSError:
            return True
    wait_for(gone)


def tools(*calls):
    return "Call these tools now: " + json.dumps(calls)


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
    {"id": "medium", "model_type": "llm", "max_model_len": 200000}]
Handler.models["/mistral/models"] = [
    {"id": "mistral-5-flash", "max_context_length": 1000000,
     "capabilities": {"completion_chat": True, "function_calling": True}}]
CUT = "[output truncated by compaction]"


def event(delta, finish=None):
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


# What oMLX streams for a tool call it can't parse: no finish_reason.
DROPPED = {"error": {"message": "Model output contains an unrecoverable tool call.",
                     "type": "server_error", "param": None, "code": "invalid_tool_call"}}
THOUGHT = event({"reasoning_content": "Update README."})
EMPTY = [event({"role": "assistant"}), event({}, "stop")]


def shown(g):
    return json.dumps(g.blocks())


def extends(older, newer):
    """Whether request `newer` starts with all messages of `older`."""
    a, b = older["messages"], newer["messages"]
    return b[:len(a)] == a


def run_big(g, n, kb=24):
    """A turn with n long tool outputs. The reply is scripted, as the fake's
    own would repeat them all."""
    command = json.dumps({"command": f"head -c {kb * 1000} /dev/zero | tr '\\0' a"})
    Handler.script = [[event({"tool_calls": [
        {"index": k, "id": f"call_{time.monotonic_ns()}_{k}", "type": "function",
         "function": {"name": "bash", "arguments": command}} for k in range(n)]}, "tool_calls")],
        [event({"content": "done"}, "stop")]]
    return turn(g, "run them")


def pick(g, label):
    g.set_model(g.preferences()["models"].index(label))


def alternates(b):
    roles = [m["role"] for m in b["messages"]]
    return all(x != y or x == "tool" for x, y in zip(roles, roles[1:]))


pid, g = launch()
try:
    g.set_local_server(f"{host}/local/v1")
    check(wait_for(lambda: "Local: roomy" in g.preferences()["models"]), "the models are listed")
    pick(g, "Local: roomy")
    turn(g, "hello")

    print("-- a dropped tool call")
    Handler.script = [[THOUGHT, DROPPED]]
    sent = turn(g, "edit the README")
    check(len(sent) == 2, f"the step is redone ({len(sent)} requests)")
    last = sent[-1]["messages"]
    check(last[-1]["role"] == "user" and "dropped" in last[-1]["content"]
          and "nudge" not in last[-1], "the model is told what happened")
    check(extends(*sent[-2:]) and alternates(sent[-1]), "nothing sent before changes")
    check("asked it to try again" in shown(g), "the user sees it")

    Handler.script = [[event({"content": "Let me edit it."}), DROPPED]]
    sent = turn(g, "edit it")
    check(len(sent) == 2 and sent[-1]["messages"][-2]["content"] == "Let me edit it.",
          "also when text came before the call")

    call = event({"tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": {
        "name": "bash", "arguments": json.dumps({"command": "echo fine"})}}]})
    Handler.script = [[call, DROPPED]]
    sent = turn(g, "two calls")
    result = sent[-1]["messages"][-1]
    check(len(sent) == 2 and result["role"] == "tool" and "fine" in result["content"]
          and "was dropped" in result["content"], "a good call beside it runs; the model is told")

    print("-- empty replies")
    Handler.script = [EMPTY] * 10
    sent = turn(g, "do something")
    Handler.script = []
    check(len(sent) == 4 and "gritcode stopped after asking 3 times" in shown(g),
          f"after three retries the turn ends ({len(sent)} requests)")
    check("do it another way" in sent[-1]["messages"][-1]["content"], "later nudges differ")
    check(all(alternates(b) for b in sent) and all(
        m["content"] or m.get("tool_calls") for m in sent[-1]["messages"]),
          "no two user messages in a row, no empty message")
    sent = turn(g, "continue")
    check(len(sent) == 1 and "do something" in json.dumps(sent[0]["messages"]),
          "\"continue\" goes on from there")
    Handler.script = [EMPTY, [call, event({}, "tool_calls")]] * 4
    check(len(turn(g, "work")) == 9, "a call that arrives starts the count again")

    print("-- another error in the stream")
    Handler.script = [[THOUGHT, {"error": {"message": "something broke", "code": None}}]]
    check(len(turn(g, "hi")) == 1 and "something broke" in shown(g), "is shown, not retried")

    print("-- old tool outputs")
    g.new_thread(P)
    pick(g, "Local: roomy")
    sent = [b for m in (10, 2, "a", "b", 2, "c")
            for b in (run_big(g, m) if isinstance(m, int) else turn(g, m)) if b.get("tools")]
    check(all(extends(a, b) for a, b in zip(sent, sent[1:])) and CUT not in json.dumps(sent),
          "are never cut while there is room")

    # The same thread as 0.8.0 saved it, which would have cut the old outputs.
    stop(pid)
    folder = os.path.join(DATA, "gritcode", "sessions")
    path = next(p for p in (os.path.join(folder, n) for n in os.listdir(folder))
                if len(json.load(open(p))["messages"]) > 20 and "a" * 24000 in open(p).read())
    saved = json.load(open(path))
    for m in saved["messages"]:
        m.pop("pruned", None)
        m.pop("prunedMarked", None)
    with open(path, "w") as f:
        json.dump(saved, f)
    before = open(path).read()
    with open(os.path.join(P, "README.md"), "w") as f:
        f.write("A project\n")
    pid, g = launch()
    time.sleep(1)
    check(open(path).read() == before, "opening a thread doesn't rewrite it")
    first, second = (turn(g, m)[0] for m in ("d", "e"))
    cut = [CUT in m["content"] for m in first["messages"] if m["role"] == "tool"]
    check(cut == [True] * 7 + [False] * 7, f"a 0.8.0 thread keeps the cuts it had ({cut})")
    check(extends(first, second), "and gets no more")
    stop(pid)
    pid, g = launch()
    third = turn(g, "f")[0]
    check(extends(second, third), "a restart changes nothing sent before, the project brief included")

    print("-- a full window")
    g.new_thread(P)
    pick(g, "Local: medium")
    sent = []
    for _ in range(3):
        sent += run_big(g, 7, 28) + turn(g, "a") + turn(g, "b")
    chat = [b for b in sent if b.get("tools")]
    summaries = sum("compact a long" in str(b["messages"][0]["content"]) for b in sent)
    breaks = sum(not extends(a, b) for a, b in zip(chat, chat[1:]))
    check(breaks == 1 and not summaries and CUT in json.dumps(chat[-1]),
          f"old outputs are cut, all at once ({breaks} time(s), {summaries} summaries)")

    print("-- a request that fails")
    g.new_thread(P)
    pick(g, "Local: medium")
    turn(g, "the first thing")
    Handler.script = [EMPTY, 500]
    turn(g, "do this")
    prompts = json.dumps(turn(g, "go on")[0]["messages"])
    check(prompts.count("do this") == 1, "after a retried step: the user's message stays")
    # Fills the window up to the next prompt, which is too long for the
    # compaction to keep anything else beside it.
    run_big(g, 17, 28)
    Handler.script = [500]
    sent = turn(g, ("x" * 99 + "\n") * 620)
    check(any("compact a long" in str(b["messages"][0]["content"]) for b in sent),
          "after a compaction:")
    last = json.dumps(turn(g, "and now?")[0]["messages"])
    check("Fake summary." in last and "xxxx" not in last, "the summary stays, the prompt goes")

    run_big(g, 17, 28)
    Handler.delay = 2
    g.send(("y" * 99 + "\n") * 620)
    seen = shown(g).count("Context compacted")
    check(wait_for(lambda: shown(g).count("Context compacted") > seen), "one more compaction,")
    g.cancel()
    g.wait_idle(timeout=20, poll=0.2)
    time.sleep(Handler.delay)  # the fake still answers it, with a scripted reply if there is one
    Handler.delay = 0.1
    last = json.dumps(turn(g, "after the cancel")[0]["messages"])
    check("Fake summary." in last and "after the cancel" in last,
          "cancelled right after: the next message still brings the summary")

    print("-- a server that fails in the middle of a turn")
    deepseek = next(m for m in g.preferences()["models"] if m.startswith("DeepSeek"))
    for name in ("Local: roomy", deepseek, "Mistral 5 Flash"):
        g.new_thread(P)
        pick(g, name)
        turn(g, "the first thing")

        def step(n):
            return [event({"tool_calls": [{"index": 0, "id": f"s{n}", "type": "function",
                    "function": {"name": "bash", "arguments": json.dumps(
                        {"command": f"echo step-{n}-done"})}}]}), event({}, "tool_calls")]

        def go(message, *replies):
            Handler.script = list(replies)
            sent = [b for b in turn(g, message) if b.get("tools")]
            Handler.script = []
            return sent

        def paired(b):
            """Every tool call has its result and the other way round, and
            Mistral gets no user message right after a result."""
            m = b["messages"]
            calls = [c["id"] for x in m for c in x.get("tool_calls") or []]
            return alternates(b) and calls == [x["tool_call_id"] for x in m if x["role"] == "tool"] \
                and not ("Mistral" in name and any(
                    x["role"] == "tool" and y["role"] == "user" for x, y in zip(m, m[1:])))

        failed = go("do the work", step(1), step(2), 500)
        check(len(failed) == 3 and "finished steps are kept" in shown(g)
              and g.status()["input"] == "", f"{name}: a 500 after two steps is shown")
        again = go("continue")[0]
        text = json.dumps(again["messages"])
        check(all(text.count(x) == 1 for x in ("do the work", '"continue"'))
              and "step-1-done" in text and "step-2-done" in text and paired(again),
              "the next message goes on from both steps")
        check(extends(failed[-1], again), "and only adds to what was sent")

        go("more work", step(3), 500)
        go("are you there", 500)
        again = go("now?")[0]
        text = json.dumps(again["messages"])
        check("step-3-done" in text and "are you there" not in text and paired(again),
              "a second failure takes back only its own message")

        go("other work", step(4), step(5), 400)
        again = go("go on")[0]
        text = json.dumps(again["messages"])
        check("step-4-done" in text and "step-5-done" not in text and "other work" in text
              and paired(again), "a refused request loses only the step that was refused")
        go("bad work", step(6), 400)
        again = go("fine")[0]
        text = json.dumps(again["messages"])
        check("step-6-done" not in text and "bad work" not in text and paired(again),
              "or the whole turn if that was its first step")

    print("-- a context size not known yet")
    g.new_thread(P)
    pick(g, "Local: roomy")
    run_big(g, 10)
    listed = Handler.models.pop("/local/v1/models")
    for what, line in (("as 0.8.0 saved it", "ModelContextWindow=1000000\n"), ("never saved", "")):
        stop(pid)
        found = 0
        for where, _, names in os.walk(DATA):
            for name in names:
                file = os.path.join(where, name)
                with open(file, errors="replace") as f:
                    lines = f.readlines()
                if any(x.startswith("[Local]") for x in lines):
                    found += 1
                    with open(file, "w") as f:
                        f.writelines(x + line if x.startswith("[Local]") else x for x in lines
                                     if not x.startswith("ContextWindows="))
        pid, g = launch()
        time.sleep(1)
        sent = turn(g, "still there?")
        check(found == 1 and len(sent) == 1 and len(json.dumps(sent[0])) > 240000,
              f"{what}, with no model list: the thread is sent whole "
              f"({found} settings file(s), requests of {[len(json.dumps(b)) for b in sent]})")
    Handler.models["/local/v1/models"] = listed

    print("-- hosted models")
    g.new_thread(P)
    pick(g, "Mistral 5 Flash")
    run_big(g, 14)
    turn(g, "a")
    check(CUT in json.dumps(turn(g, "b")[0]), "still get old outputs cut")
finally:
    os.kill(pid, 15)

print(f"{failures} failure(s); data in {DATA}" if failures else "all ok")
if not failures:
    shutil.rmtree(DATA, ignore_errors=True)
sys.exit(1 if failures else 0)
