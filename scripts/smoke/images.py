#!/usr/bin/env python3
"""
Smoke test for images on local models: attached ones and the agent's own go
into the conversation for a model with vision, old ones are dropped several at
a time, a server that refuses them gets them another way, and a text-only
model gets none, with a warning when one is attached.

Usage:
    python3 scripts/smoke/images.py build/gritcode

Runs the app only through ~/.local/share/grit-dev/run-hidden.sh, with every
provider pointed at a local fake (fake_model.py).
"""

import base64
import json
import os
import random
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from grit import Grit  # noqa: E402
from fake_model import Handler, images_of, serve, text_of  # noqa: E402

LAUNCHER = os.path.expanduser("~/.local/share/grit-dev/run-hidden.sh")
BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/gritcode")
DATA = os.path.realpath(tempfile.mkdtemp(prefix="grit-images-"))
PORT = int(os.environ.get("GRIT_MCP_PORT") or random.randint(19100, 19190))
P = os.path.join(DATA, "P")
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


def png(name, width=40, height=30, shade=0):
    """Writes P/name, a plain grey PNG; returns its path."""
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))
    data = (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + bytes([shade]) * width) * height))
            + chunk(b"IEND", b""))
    path = os.path.join(P, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


def sent_as(path):
    with open(path, "rb") as f:
        return "data:image/png;base64," + base64.b64encode(f.read()).decode()


def size_of(url):
    return struct.unpack(">II", base64.b64decode(url.split(",")[1])[16:24])


def turn(g, message, images=()):
    """Attaches `images`, sends `message`; returns the requests it made."""
    before = len(Handler.bodies)
    if images:
        g.set_input("", images)
    g.send(message)
    time.sleep(0.3)
    g.wait_idle(timeout=60, poll=0.1)
    return Handler.bodies[before:]


def tools(*calls):
    return "Call these tools now: " + json.dumps(calls)


def view(*paths):
    return tools(*[["view_image", {"path": p}] for p in paths])


def offered(body):
    return {t["function"]["name"] for t in body["tools"]} & {"view_image", "ask_vision"}


def shown(body):
    """All images in a request, in order."""
    return [u for m in body["messages"] for u in images_of(m)]


def pick(g, label):
    g.set_model(g.preferences()["models"].index("Local: " + label))


for d in (P, os.path.join(DATA, "gritcode")):
    os.makedirs(d)
with open(os.path.join(DATA, "gritcode", "sessions.json"), "w") as f:
    json.dump({"sessions": [{"cwd": P, "lastUsed": "2026-12-19T10:00:00", "title": "First"}],
               "lastActiveCwd": P}, f)

fake = serve(0.05)
root = fake.removesuffix("/chat/completions")
Handler.models["/local/v1/models"] = [
    {"id": "sees", "model_type": "vlm", "max_model_len": 200000},
    {"id": "sees-little", "model_type": "vlm", "max_model_len": 40000},
    {"id": "reads", "model_type": "llm", "max_model_len": 200000},
    {"id": "unsaid", "max_model_len": 200000},
]
pid = int(subprocess.check_output(
    [LAUNCHER, BIN, f"GRIT_MCP_PORT={PORT}", f"GRIT_FREE_MODEL_URL={fake}",
     f"GRIT_MISTRAL_URL={root}/mistral", "GRIT_MISTRAL_API_KEY=smoke-test-key",
     f"GRIT_DEEPSEEK_URL={root}/deepseek", "GRIT_DEEPSEEK_API_KEY=smoke-test-key"],
    env=dict(os.environ, GRIT_TEST_DATA=DATA), stderr=subprocess.DEVNULL))
try:
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
            break
        except OSError:
            time.sleep(0.2)
    g = Grit(port=PORT)
    g.set_local_server(f"{root}/local/v1")
    check(wait_for(lambda: len([m for m in g.preferences()["models"]
                                if m.startswith("Local: ")]) == 4), "the models are listed")

    print("-- a model with vision")
    pick(g, "sees")
    a, b = png("a.png", shade=10), png("b.png", shade=20)
    sent = turn(g, "what is this?", [a])
    last = sent[-1]["messages"][-1]
    check(images_of(last) == [sent_as(a)], "an attached image is in the message")
    check(text_of(last).startswith("what is this?") and "a.png" in text_of(last),
          "with the text and where it is stored")
    check(offered(sent[-1]) == {"view_image"}, "it is offered view_image, not ask_vision")
    sent = turn(g, view("b.png"))
    last = sent[-1]["messages"][-1]
    check(len(sent) == 2 and last["role"] == "tool" and images_of(last) == [sent_as(b)],
          "view_image puts the image in its result")
    check(shown(sent[-1]) == [sent_as(a), sent_as(b)], "earlier images stay")
    check(sum("image" in str(x.get("type")).lower() for x in g.blocks()) == 2,
          "the chat shows both")
    with open(os.path.join(P, "data.bin"), "wb") as f:
        f.write(b"\x7fELF\0\1\2" * 9000)
    with open(os.path.join(P, "text.txt"), "w", encoding="utf-8") as f:
        f.write("caf\u00e9\nend\n")
    with open(os.path.join(P, "fake.png"), "w") as f:
        f.write("not an image")
    with open(b, "rb") as f, open(os.path.join(P, "cut.png"), "wb") as out:
        out.write(f.read()[:45])
    sent = turn(g, view("fake.png", "cut.png", "none.png"))
    results = [text_of(m) for m in sent[-1]["messages"][-3:]]
    check(all(r.startswith("Error: ") for r in results) and len(shown(sent[-1])) == 2,
          f"files that are no images get an error ({results})")
    sent = turn(g, tools(["read_file", {"path": "a.png"}], ["read_file", {"path": "data.bin"}],
                         ["read_file", {"path": "text.txt"}]))
    results = [text_of(m) for m in sent[-1]["messages"][-3:]]
    check("view_image" in results[0] and "binary" in results[1] and max(map(len, results)) < 300,
          f"read_file doesn't return binary data ({results[:2]})")
    check(results[2] == "1\tcaf\u00e9\n2\tend\n", "and still reads text")
    png("big.png", 3000, 1500)
    sent = turn(g, view("big.png"))
    check(size_of(shown(sent[-1])[-1]) == (2048, 1024), "a large one is scaled down")

    print("-- dropping old images")
    g.new_thread(P)
    ref = png("ref.png", shade=99)
    turn(g, "older attachment", [png("old.png", shade=98)])
    shots = [png(f"s{i}.png", shade=100 + i) for i in range(12)]
    counts, changed, missed = [], 0, 0
    previous = []
    for s in shots:
        body = turn(g, view(s))[-1]
        now = shown(body)
        counts.append(len(now))
        changed += now[:len(previous)] != previous
        previous = now
        missed += now[-1:] != [sent_as(s)]
    check(not missed, "each new one is shown")
    check(max(counts) == 8 and min(counts[7:]) >= 4, f"never more than 8 ({counts})")
    check(changed <= 3, f"dropped several at a time ({changed} times)")
    gone = next(m for m in body["messages"] if "old.png" in text_of(m))
    check(not images_of(gone) and "view_image" in text_of(gone), "a dropped one leaves its path")
    stored = text_of(gone).split("\n  - ")[1].split(" (")[0]
    check(os.path.isfile(stored) and shown(turn(g, view(stored))[-1])[-1]
          == sent_as(os.path.join(P, "old.png")), "which shows it again")
    many = [png(f"m{i}.png", shade=150 + i) for i in range(10)]
    sent = turn(g, view(*many))
    check(shown(sent[-1])[-10:] == [sent_as(m) for m in many],
          "images looked at together are all shown once")
    g.set_input("", [ref])
    calls = [["view_image", {"path": s}] for s in shots[:9]]
    sent = turn(g, tools(*calls))
    check(sent_as(ref) in shown(sent[-1]), "the latest message keeps its attachment")

    print("-- a small context window")
    g.new_thread(P)
    pick(g, "sees-little")
    wide = [png(f"w{i}.png", 2000, 1600, 200 + i) for i in range(3)]  # about 4100 tokens each
    for w in wide:
        sent = turn(g, view(w))
    check(shown(sent[-1])[-1] == sent_as(wide[-1]) and len(shown(sent[-1])) < 3,
          "images are dropped by size as well")
    check(not any("compact a long" in text_of(x["messages"][0]) for x in sent),
          "which needs no summary")

    print("-- a server that refuses images")
    pick(g, "sees")
    g.new_thread(P)
    Handler.refuse_images = ("tool",)
    sent = turn(g, view(a))
    last = sent[-1]["messages"][-1]
    check(len(sent) == 3 and last["role"] == "user" and images_of(last) == [sent_as(a)],
          "in tool results: they follow in a user message")
    sent = turn(g, "and now?")
    check(len(sent) == 1, "which it remembers")
    roles = [m["role"] for m in sent[-1]["messages"]]
    check(not any(x == y == "user" for x, y in zip(roles, roles[1:])),
          "no two user messages in a row")
    Handler.refuse_images = ("tool", "user")
    sent = turn(g, "still there?")
    check(not shown(sent[-1]) and offered(sent[-1]) == {"ask_vision"},
          "in all messages: it goes back to ask_vision")
    check("refused the images" in json.dumps(g.blocks()), "and says so")
    Handler.refuse_images = ()

    print("-- a text-only model")
    g.new_thread(P)
    pick(g, "reads")
    check(g.status()["imageWarning"] == "", "no warning without an image")
    g.set_input("", [a])
    warning = g.status()["imageWarning"]
    check("can't see images" in warning and "reads" in warning, f"one with it ({warning!r})")
    pick(g, "sees")
    check(g.status()["imageWarning"] == "", "gone with a model that sees")
    pick(g, "reads")
    check(g.status()["imageWarning"] != "", "and back")
    sent = turn(g, "what is this?")
    check(not shown(sent[-1]) and "can't see" in text_of(sent[-1]["messages"][-1])
          and offered(sent[-1]) == set(), "it is told so, and has no image tool")
    sent = turn(g, tools(["read_file", {"path": "a.png"}]))
    check("can't see images" in text_of(sent[-1]["messages"][-1]), "read_file tells it as well")
    check(g.status()["imageWarning"] == "", "the warning goes when it is sent")
    pick(g, "sees")
    check(shown(turn(g, "and you?")[-1]) == [sent_as(a)], "a model with vision then sees it")

    print("-- other models")
    for label in ("Local: unsaid", "Kilo Free"):
        g.set_model(g.preferences()["models"].index(label))
        sent = turn(g, "hello")
        check(not shown(sent[-1]) and "ask_vision tool" in json.dumps(sent[-1]["messages"])
              and offered(sent[-1]) == {"ask_vision"}
              and not any("images" in m for m in sent[-1]["messages"]),
              f"{label} keeps ask_vision")
        sent = turn(g, tools(["read_file", {"path": "a.png"}]))
        check("Use ask_vision" in text_of(sent[-1]["messages"][-1]), "and read_file points to it")
    check(all("/local/" in p for p, b in zip(Handler.paths, Handler.bodies) if shown(b)),
          "no image went anywhere but the local server")
finally:
    os.kill(pid, 15)

print(f"{failures} failure(s); data in {DATA}" if failures else "all ok")
if not failures:
    shutil.rmtree(DATA, ignore_errors=True)
sys.exit(1 if failures else 0)
