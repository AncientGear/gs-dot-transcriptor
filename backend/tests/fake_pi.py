"""A tiny stand-in for `pi --mode rpc` used by the tests.

It answers the commands the translator uses with the shapes in Pi's
``docs/rpc-commands.md``: ``get_state`` (with the current ``model`` object),
``get_available_models`` (``data.models``) and ``set_model`` (``data`` = the
chosen model; an unknown model is a failed response). For ``prompt`` it streams
the text between <translate> tags back upper-cased, in two deltas. Special
inputs:
* "CRASH" makes the process exit mid-run;
* "SLOW" never settles (to exercise the timeout path);
* "FAIL" ends the run with an assistant error.
Any argv is accepted (the real flags are passed through); ``--model p/m`` picks
the initial model like the real engine does.
"""

import json
import re
import sys

MODELS = [
    {
        "id": "alpha",
        "name": "Alpha",
        "provider": "fake",
        "api": "fake",
        "baseUrl": "http://127.0.0.1",
        "reasoning": False,
        "input": ["text"],
        "contextWindow": 32000,
        "maxTokens": 4096,
        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
    },
    {
        "id": "beta",
        "name": "Beta",
        "provider": "fake",
        "api": "fake",
        "baseUrl": "http://127.0.0.1",
        "reasoning": True,
        "input": ["text"],
        "contextWindow": 200000,
        "maxTokens": 8192,
    },
    {
        "id": "claude-haiku-5-5",
        "name": "Claude Haiku 5.5",
        "provider": "claude-bridge",
        "api": "fake",
        "baseUrl": "http://127.0.0.1",
        "reasoning": True,
        "input": ["text"],
        "contextWindow": 200000,
    },
]


def find(provider, model_id):
    for model in MODELS:
        if model["provider"] == provider and model["id"] == model_id:
            return model
    return None


def emit(record):
    sys.stdout.write(json.dumps(record) + "\n")
    sys.stdout.flush()


current = MODELS[0]
argv = sys.argv[1:]
if "--model" in argv:
    index = argv.index("--model")
    selected = argv[index + 1] if len(argv) > index + 1 else ""
    provider, _, model_id = selected.partition("/")
    current = find(provider, model_id) or current

turns = 0
for raw in sys.stdin:
    cmd = json.loads(raw)
    rid, kind = cmd.get("id"), cmd.get("type")
    if kind == "get_state":
        emit(
            {
                "id": rid,
                "type": "response",
                "command": kind,
                "success": True,
                "data": {
                    "model": current,
                    "thinkingLevel": "off",
                    "isStreaming": False,
                    "isCompacting": False,
                    "messageCount": turns,
                    "pendingMessageCount": 0,
                },
            }
        )
    elif kind == "get_available_models":
        emit(
            {
                "id": rid,
                "type": "response",
                "command": kind,
                "success": True,
                "data": {"models": MODELS},
            }
        )
    elif kind == "set_model":
        chosen = find(cmd.get("provider"), cmd.get("modelId"))
        if chosen is None:
            emit(
                {
                    "id": rid,
                    "type": "response",
                    "command": kind,
                    "success": False,
                    "error": f"model not available: {cmd.get('provider')}/{cmd.get('modelId')}",
                }
            )
        else:
            current = chosen
            emit({"id": rid, "type": "response", "command": kind, "success": True, "data": chosen})
    elif kind in ("new_session", "abort"):
        turns = 0
        emit({"id": rid, "type": "response", "command": kind, "success": True, "data": {}})
        if kind == "abort":
            emit({"type": "agent_settled"})
    elif kind == "prompt":
        emit({"id": rid, "type": "response", "command": kind, "success": True, "data": {"disposition": "started"}})
        match = re.search(r"<translate>\n(.*)\n</translate>", cmd["message"], re.S)
        text = match.group(1) if match else None
        if text == "CRASH":
            sys.exit(3)
        if text == "SLOW":
            continue
        emit({"type": "agent_start"})
        if text == "FAIL":
            emit({"type": "message_end", "message": {"role": "assistant", "stopReason": "error", "errorMessage": "quota exceeded"}})
        else:
            out = (
                text.upper()
                if text is not None
                else '{"is_question": true, "question": "Q?", "points": ["a", "b", "c"], "answer": "A"}'
            )
            half = len(out) // 2
            for delta in (out[:half], out[half:]):
                emit({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": delta}})
        turns += 1
        emit({"type": "agent_end"})
        emit({"type": "agent_settled"})
    else:
        emit({"id": rid, "type": "response", "command": kind, "success": False, "error": "unknown"})
