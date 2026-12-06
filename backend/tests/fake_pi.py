"""A tiny stand-in for `pi --mode rpc` used by the tests.

It answers get_state/new_session/abort, and for `prompt` streams the text
between <translate> tags back upper-cased, in two deltas. Special inputs:
* "CRASH" makes the process exit mid-run;
* "SLOW" never settles (to exercise the timeout path);
* "FAIL" ends the run with an assistant error.
Any argv is accepted (the real flags are passed through).
"""

import json
import re
import sys


def emit(record):
    sys.stdout.write(json.dumps(record) + "\n")
    sys.stdout.flush()


turns = 0
for raw in sys.stdin:
    cmd = json.loads(raw)
    rid, kind = cmd.get("id"), cmd.get("type")
    if kind == "get_state":
        emit({"id": rid, "type": "response", "command": kind, "success": True, "data": {"turns": turns}})
    elif kind in ("new_session", "abort"):
        turns = 0
        emit({"id": rid, "type": "response", "command": kind, "success": True, "data": {}})
        if kind == "abort":
            emit({"type": "agent_settled"})
    elif kind == "prompt":
        emit({"id": rid, "type": "response", "command": kind, "success": True, "data": {"disposition": "started"}})
        text = re.search(r"<translate>\n(.*)\n</translate>", cmd["message"], re.S).group(1)
        if text == "CRASH":
            sys.exit(3)
        if text == "SLOW":
            continue
        emit({"type": "agent_start"})
        if text == "FAIL":
            emit({"type": "message_end", "message": {"role": "assistant", "stopReason": "error", "errorMessage": "quota exceeded"}})
        else:
            out = text.upper()
            half = len(out) // 2
            for delta in (out[:half], out[half:]):
                emit({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": delta}})
        turns += 1
        emit({"type": "agent_end"})
        emit({"type": "agent_settled"})
    else:
        emit({"id": rid, "type": "response", "command": kind, "success": False, "error": "unknown"})
