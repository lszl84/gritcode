#!/usr/bin/env python3
"""
Smoke test for the Mistral provider: what its chat requests carry, which
endpoint they go to, and which provider a thread's images go to.

Usage:
    python3 scripts/smoke/mistral.py build/gritcode

Runs the app only through ~/.local/share/grit-dev/run-hidden.sh (invisible
Xvfb, temp HOME and data dir), with the free model, DeepSeek and Mistral's
two endpoints all pointed at a local fake (fake_model.py), each under its
own path, and made-up DeepSeek and Mistral keys from the environment, so
nothing reaches either provider.
"""

import base64
import json
import os
import random
import re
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
DATA = tempfile.mkdtemp(prefix="grit-mistral-")
PORT = int(os.environ.get("GRIT_MCP_PORT") or random.randint(18900, 18999))
failures = 0


def check(cond, what):
    global failures
    print(("ok    " if cond else "FAIL  ") + what)
    failures += not cond


def system_text(body):
    content = body["messages"][0].get("content") or ""
    return content if isinstance(content, str) else json.dumps(content)


def chat_bodies(since=0):
    """The chat requests the fake got from request number `since` on, each
    with the path it came in on as "path", without the project brief's (a
    one-off the new thread starts)."""
    return [dict(b, path=p) for b, p in zip(Handler.bodies[since:], Handler.paths[since:])
            if not system_text(b).startswith("You write the project brief")]


def wait_for(cond, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.2)
    return False


def turn(g, message):
    """Sends `message` in the selected thread; returns the turn's requests."""
    before = len(Handler.bodies)
    g.send(message)
    g.wait_idle(timeout=60, poll=0.2)
    return chat_bodies(before)


P = os.path.join(DATA, "P")
os.makedirs(P)
os.makedirs(os.path.join(DATA, "gritcode"))
with open(os.path.join(DATA, "gritcode", "sessions.json"), "w") as f:
    json.dump({"sessions": [{"cwd": P, "lastUsed": "2026-12-19T10:00:00",
                             "title": "First thread"}],
               "lastActiveCwd": P}, f)

fake = serve(0.3)
root = fake.removesuffix("/chat/completions")
env = dict(os.environ, GRIT_TEST_DATA=DATA)
pid = int(subprocess.check_output(
    [LAUNCHER, BIN, f"GRIT_MCP_PORT={PORT}", f"GRIT_FREE_MODEL_URL={fake}",
     f"GRIT_MISTRAL_URL={root}/global", f"GRIT_MISTRAL_EU_URL={root}/eu",
     "GRIT_MISTRAL_API_KEY=smoke-test-key",
     f"GRIT_DEEPSEEK_URL={root}/deepseek", "GRIT_DEEPSEEK_API_KEY=smoke-test-key"],
    env=env, stderr=subprocess.DEVNULL))
try:
    # Wait for this instance's own port (Grit would also try the next ones).
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
            break
        except OSError:
            time.sleep(0.2)
    g = Grit(port=PORT)
    prefs = g.preferences()
    check(prefs.get("hasMistralKey"), "the Mistral key from the environment is seen")
    flash = prefs["models"].index("Mistral 5 Flash")
    first = next(t["id"] for t in g.list_threads()["threads"] if t["cwd"] == P)

    print("-- the cache key")
    check(g.set_model(flash).get("modelIndex") == 200, "Mistral 5 Flash is selected")
    sent = turn(g, "hello")
    check(len(sent) == 1 and sent[0]["model"] == "mistral-5-flash",
          "the turn goes to the Mistral model")
    check(sent and sent[0].get("prompt_cache_key") == "gritcode-" + first,
          "its request carries the thread's cache key")
    sent = turn(g, "Call the bash tool now with exactly this command: echo hi")
    check(len(sent) == 2 and {b.get("prompt_cache_key") for b in sent} == {"gritcode-" + first},
          "every step of a tool loop carries the same key")

    second = g.new_thread(P)["threadId"]
    sent = turn(g, "hello again")
    check(sent and sent[0].get("prompt_cache_key") == "gritcode-" + second and second != first,
          "another thread has its own key")

    sent = turn(g, 'Call these tools now: [["task", {"description": "look", "prompt": "say ok"}]]')
    child = [b for b in sent if "You are a subagent" in system_text(b)]
    key = child[0].get("prompt_cache_key", "") if child else ""
    check(re.fullmatch("gritcode-[0-9a-f]{16}", key) and key != "gritcode-" + second,
          f"a subagent has its own key too ({key})")

    check(g.set_model(0).get("modelIndex") == 0, "Kilo Free is selected")
    sent = turn(g, "hello")
    check(sent and sent[0]["model"] == "kilo-auto/free" and "prompt_cache_key" not in sent[0],
          "a request to another provider carries no cache key")

    print("-- the EU endpoint")
    g.set_model(flash)
    check(prefs.get("mistralEuEndpoint") is False, "it is off by default")
    check(wait_for(lambda: "/global/models" in Handler.gets),
          "the model list was asked of the global endpoint")
    check(all(b["path"] == "/global/chat/completions" for b in chat_bodies()
              if b["model"] == "mistral-5-flash"),
          "and every Mistral request so far went there")
    check(g.set_mistral_eu(True).get("mistralEuEndpoint") is True
          and g.preferences().get("mistralEuEndpoint") is True, "turning it on is saved")
    check(wait_for(lambda: "/eu/models" in Handler.gets),
          "the model list is asked of the EU endpoint")
    sent = turn(g, "Call the bash tool now with exactly this command: echo eu")
    check(len(sent) == 2 and all(b["path"] == "/eu/chat/completions" for b in sent),
          "the next turn goes to the EU endpoint, tool loop included")
    check(all(b.get("prompt_cache_key") == "gritcode-" + second for b in sent),
          "with the thread's cache key")
    g.set_mistral_eu(False)
    sent = turn(g, "hello")
    check(sent and sent[0]["path"] == "/global/chat/completions",
          "turning it off goes back to the global endpoint")

    # Both keys are saved, so either provider could take an image; it has to
    # be the one the thread is on.
    print("-- ask_vision")
    with open(os.path.join(P, "shot.png"), "wb") as f:  # 1x1, transparent
        f.write(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA"
            "60e6kgAAAABJRU5ErkJggg=="))

    def look(g):
        """Has the selected model call ask_vision; returns (path, model) of
        each request that carried an image."""
        sent = turn(g, 'Call these tools now: [["ask_vision", {"path": "shot.png"}]]')
        return [(b["path"], b["model"]) for b in sent
                if any(isinstance(m.get("content"), list)
                       and any(part.get("type") == "image_url" for part in m["content"])
                       for m in b["messages"])]

    check(prefs.get("hasDeepseekKey"), "a DeepSeek key is saved as well")
    check(look(g) == [("/global/chat/completions", "mistral-5-flash")],
          "a Mistral thread's image goes to Mistral, not to DeepSeek")
    g.set_mistral_eu(True)
    check(look(g) == [("/eu/chat/completions", "mistral-5-flash")],
          "to its EU endpoint when that is on")
    g.set_mistral_eu(False)
    g.set_model(prefs["models"].index("DeepSeek Flash"))
    check(look(g) == [("/deepseek/chat/completions", "deepseek-v4-flash-vision-exp")],
          "a DeepSeek thread's image goes to DeepSeek")
    g.set_model(0)
    check(look(g) == [("/deepseek/chat/completions", "deepseek-v4-flash-vision-exp")],
          "the free model has no provider of its own: DeepSeek's key comes first")
finally:
    os.kill(pid, 15)

print(f"{failures} failure(s); data in {DATA}" if failures else "all ok")
if not failures:
    shutil.rmtree(DATA, ignore_errors=True)
sys.exit(1 if failures else 0)
