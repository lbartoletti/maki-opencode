#!/usr/bin/env python3
"""Stand-in for the opencode binary in the proxy tests.

`models` prints two opencode ids and one of another provider. `run` appends
its argv, cwd, session and OPENCODE_CONFIG_DIR to $FAKE_OPENCODE_LOG, then
prints the events `opencode run --format json` prints: a tool call and a text
part that echoes the prompt. Some model names change that: missing-free fails
at once, limited-free fails after step_start, late-error-free fails after its
answer, and slow-free waits $FAKE_SLEEP seconds (default 30) first.
"""

import json
import os
import sys
import time

args = sys.argv[1:]
if args[:1] == ["models"]:
    print("opencode/alpha-free\nopencode/beta-free\nother/gamma")
    sys.exit(0)

model = args[args.index("-m") + 1]
session = args[args.index("-s") + 1] if "-s" in args else "ses_fake_%d" % os.getpid()
prompt = args[args.index("--") + 1]

with open(os.environ["FAKE_OPENCODE_LOG"], "a") as f:
    record = {"argv": args, "cwd": os.getcwd(), "session": session, "config": os.environ.get("OPENCODE_CONFIG_DIR")}
    f.write(json.dumps(record) + "\n")


def emit(kind, **fields):
    print(json.dumps(dict(type=kind, sessionID=session, **fields)), flush=True)


if model == "opencode/missing-free":
    emit("error", error={"type": "provider.no-route", "message": "Model unavailable: " + model})
    sys.exit(1)
emit("step_start", part={"type": "step-start"})
if model == "opencode/limited-free":
    emit("error", error={"type": "provider.free-limit", "message": "Free usage limit reached.", "status": 429})
    sys.exit(1)
if model == "opencode/slow-free":
    time.sleep(float(os.environ.get("FAKE_SLEEP", "30")))
emit("tool_use", part={"type": "tool", "tool": "shell", "state": {"status": "completed", "input": {"command": "ls"}}})
emit("text", part={"type": "text", "text": "echo: " + prompt})
emit("step_finish", part={"type": "step-finish", "tokens": {"input": 10, "output": 3, "reasoning": 1}})
if model == "opencode/late-error-free":
    emit("error", error={"type": "provider.free-limit", "message": "Free usage limit reached.", "status": 429})
    sys.exit(1)
