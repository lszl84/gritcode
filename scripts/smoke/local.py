#!/usr/bin/env python3
"""
Smoke test for local models: which models are offered, what their requests
carry, and that nothing of a local model's thread goes to another provider.

Usage:
    python3 scripts/smoke/local.py build/gritcode

Runs the app only through ~/.local/share/grit-dev/run-hidden.sh (invisible
Xvfb, temp HOME and data dir), with the free model, DeepSeek, Mistral and the
local server all pointed at a local fake (fake_model.py), each under its own
path, and made-up DeepSeek and Mistral keys from the environment.
"""

import base64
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
DATA = tempfile.mkdtemp(prefix="grit-local-")
PORT = int(os.environ.get("GRIT_MCP_PORT") or random.randint(18900, 18999))
CHAT = "/local/v1/chat/completions"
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


def stop(pid):
    """Ends the app and waits until its port is free again."""
    os.kill(pid, 15)

    def gone():
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
            return False
        except OSError:
            return True
    wait_for(gone)


def turn(g, message):
    """Sends `message`; returns the requests it made, with "path" and "auth"."""
    before = len(Handler.bodies)
    g.send(message)
    g.wait_idle(timeout=90, poll=0.2)
    return [dict(b, path=p, auth=a) for b, p, a in
            zip(Handler.bodies[before:], Handler.paths[before:], Handler.auths[before:])]


def pick(g, label):
    return g.set_model(g.preferences()["models"].index(label))


def local_rows(g):
    return [m for m in g.preferences()["models"] if m.startswith("Local: ")]


def tools(*calls):
    return "Call these tools now: " + json.dumps(calls)


P = os.path.join(DATA, "P")
os.makedirs(P)
os.makedirs(os.path.join(DATA, "gritcode"))
with open(os.path.join(DATA, "gritcode", "sessions.json"), "w") as f:
    json.dump({"sessions": [{"cwd": P, "lastUsed": "2026-12-19T10:00:00",
                             "title": "First thread"}],
               "lastActiveCwd": P}, f)
with open(os.path.join(P, "shot.png"), "wb") as f:  # 1x1, transparent
    f.write(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA"
        "60e6kgAAAABJRU5ErkJggg=="))

fake = serve(0.2)
root = fake.removesuffix("/chat/completions")
host = root.removeprefix("http://")
# Named like DeepSeek's and Mistral's own models, which they must not pass for.
Handler.models["/local/v1/models"] = [
    {"id": "org--deepseek-coder-pro", "model_type": "vlm", "max_model_len": 200000},
    {"id": "mistral-text", "model_type": "llm", "max_model_len": 32768},
    {"id": "some-tts", "model_type": "audio_tts"},
    {"id": "nomic-embed-text"},
    {"id": "S3TokenizerV2", "model_type": "llm"},
]
pid, g = launch()
try:
    print("-- the server and its models")
    check(g.preferences()["localServer"] == "" and not local_rows(g), "none at first")
    for typed, want in [("localhost:9", "http://localhost:9/v1"),
                        (" https://box.lan/api/v1/ ", "https://box.lan/api/v1"),
                        ("127.0.0.1:9/v1/chat/completions", "http://127.0.0.1:9/v1"),
                        ("http://", ""), ("", "")]:
        got = g.set_local_server(typed).get("localServer")
        check(got == want, f"{typed!r} is saved as {got!r}")
    g.set_local_server(f"{host}/local/v1")
    check(wait_for(lambda: local_rows(g)), "its models show in the dropdown")
    check(local_rows(g) == ["Local: deepseek-coder-pro", "Local: mistral-text"],
          f"the chat models only ({local_rows(g)})")

    print("-- requests")
    pick(g, "Local: deepseek-coder-pro")
    sent = turn(g, "hello")
    check(sent and all(b["path"] == CHAT for b in sent), "a turn goes to the local server")
    check(sent and sent[-1]["model"] == "org--deepseek-coder-pro", "with the server's model id")
    check(sent and all(b["auth"] is None for b in sent), "and no key, as none is set")
    check(sent and "reasoning_effort" not in sent[-1] and "prompt_cache_key" not in sent[-1],
          "and no provider-specific fields")

    sent = turn(g, tools(["write_file", {"path": "big.txt", "content": "some text \u00e9\n" * 5000}]))
    args = [tc["function"]["arguments"] for m in sent[-1]["messages"]
            for tc in m.get("tool_calls", [])]
    check(len(sent) == 2 and args, "a tool loop works")
    parsed = json.loads(args[-1])
    check(parsed["path"] == "big.txt" and len(args[-1]) < 40000,
          f"a long tool call goes back shortened, still valid JSON ({len(args[-1])} chars)")
    check(all(isinstance(m["content"], str) for m in sent[-1]["messages"]),
          "every message has text content")

    print("-- nothing leaves the local server")
    sent = turn(g, tools(["task", {"description": "look", "prompt": "say ok"}]))
    check(len(sent) == 3 and {(b["path"], b["model"]) for b in sent}
          == {(CHAT, "org--deepseek-coder-pro")}, "a subagent runs on the same model")
    look = tools(["ask_vision", {"path": "shot.png"}])
    sent = turn(g, look)
    check(len(sent) == 3 and {b["path"] for b in sent} == {CHAT}, "an image goes to it as well")
    g.new_thread(P)
    pick(g, "Local: mistral-text")
    sent = turn(g, look)
    chat = [b for b in sent if b.get("tools")]  # not the project brief, if it's written now
    check(len(chat) == 2 and {b["path"] for b in sent} == {CHAT}
          and "can't see images" in chat[-1]["messages"][-1]["content"],
          "a text-only model gets an error instead of another provider's eyes")
    briefs = [p for b, p in zip(Handler.bodies, Handler.paths)
              if str(b["messages"][0]["content"]).startswith("You write the project brief")]
    check(briefs and set(briefs) == {CHAT}, "the project brief is written there")

    print("-- a small context window, filled during a tool loop")
    big = "head -c 24000 /dev/zero | tr '\\0' a"
    turn(g, tools(*[["bash", {"command": big}]] * 2))
    sent = turn(g, tools(*[["bash", {"command": big}]] * 3))
    check(any("compact a long" in b["messages"][0]["content"] for b in sent),
          "the older part is summarized")
    last = sent[-1]["messages"]
    check(any(m["role"] == "user" and "Fake summary." in m["content"] for m in last),
          "the summary reaches the model as a user turn")
    check(all(b["max_tokens"] < 32768 for b in sent), "max_tokens stays inside the window")

    print("-- servers that tell the window only once a model is loaded")
    Handler.models["/v1/models"] = [{"id": "big:latest"}, {"id": "lm/big"}, {"id": "silent"}]
    # (name, path of its own API, its answer before and after loading)
    servers = [
        ("big:latest", "/api/ps", {"models": []},
         {"models": [{"name": "big:latest", "model": "big:latest", "context_length": 200000}]}),
        ("lm/big", "/api/v1/models",
         {"models": [{"key": "lm/big", "loaded_instances": [], "max_context_length": 900000}]},
         {"models": [{"key": "lm/big", "max_context_length": 900000, "loaded_instances": [
             {"id": "lm/big", "config": {"context_length": 200000}}]}]}),
    ]
    # In lines: Linux takes many seconds to draw the fake's reply otherwise.
    fill = tools(*[["bash", {"command": big + " | fold -w 80"}]] * 5)
    compacted = lambda sent: any("compact a long" in b["messages"][0]["content"] for b in sent)
    for name, path, before, after in servers:
        label = "Local: " + name.split("/")[-1]
        Handler.models.pop("/api/ps", None)
        Handler.models.pop("/api/v1/models", None)
        Handler.models[path] = before
        g.set_local_server(host)
        check(wait_for(lambda: label in local_rows(g)), f"{name} is listed")
        time.sleep(0.5)
        g.new_thread(P)
        pick(g, label)
        asked = Handler.gets.count(path)
        Handler.models[path] = after
        turn(g, "hello")
        check(wait_for(lambda: Handler.gets.count(path) > asked), f"{path} is asked after a reply")
        time.sleep(0.5)
        check(not compacted(turn(g, fill)), "and its window is used in full")
        Handler.models[path] = before
        g.set_local_server(host)
        time.sleep(0.7)
        check(not compacted(turn(g, "more")), "also after the model is unloaded")
    g.new_thread(P)
    pick(g, "Local: silent")
    check(compacted(turn(g, fill)), "a model whose window nobody tells gets the small one")
    g.set_local_server(f"{host}/local/v1")
    wait_for(lambda: "Local: mistral-text" in local_rows(g))
    pick(g, "Local: mistral-text")

    print("-- the server goes away")
    lists = Handler.gets.count("/local/v1/models")
    Handler.models["/local/v1/models"] = Handler.models["/local/v1/models"][:1]
    g.set_local_server(f"{host}/local/v1")
    check(wait_for(lambda: Handler.gets.count("/local/v1/models") > lists), "the list is fetched again")
    time.sleep(0.5)
    check("Local: mistral-text" in local_rows(g), "the selected model stays though it's gone")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        dead = s.getsockname()[1]
    g.set_local_server(f"127.0.0.1:{dead}")
    sent = turn(g, "hello?")
    check(not sent, "with the server down, the turn goes nowhere else")
    check("Can't reach the local model server" in json.dumps(g.blocks()), "and says why")

    stop(pid)
    pid, g = launch()
    prefs = g.preferences()
    check(prefs["modelIndex"] == 300 and local_rows(g) == ["Local: mistral-text"],
          "after a restart the model is still selected")
    check(not turn(g, "hello?"), "and still falls back to no one")
    g.set_local_server(f"{host}/local/v1")
    check(wait_for(lambda: "Local: deepseek-coder-pro" in local_rows(g)),
          "its models are back with the server")
    sent = turn(g, "hello")
    check(sent and sent[0]["model"] == "mistral-text", "the restored model is the one picked")
    g.set_model(0)
    g.set_local_server("")
    check(not local_rows(g), "removing the server removes its models")
finally:
    os.kill(pid, 15)

print(f"{failures} failure(s); data in {DATA}" if failures else "all ok")
if not failures:
    shutil.rmtree(DATA, ignore_errors=True)
sys.exit(1 if failures else 0)
