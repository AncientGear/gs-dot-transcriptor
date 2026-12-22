"""Interview assist prompt and strict JSON reply parsing (S4).

The assist call goes through the same Pi/gentle-shell engine used for
translation. Its reply must be a single JSON object
``{"is_question": bool, "question": str, "points": [str], "answer": str}``;
code fences are stripped before parsing and anything invalid is reported as an
assist error instead of crashing the session.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from .config import SUPPORTED_LANGS

_FENCE_RE = re.compile(r"```(?:[a-zA-Z0-9_-]+)?\s*\n?(.*?)```", re.S)


@dataclass(frozen=True)
class AssistReply:
    is_question: bool
    question: str
    points: list[str]
    answer: str


def build_assist_prompt(
    *,
    profile: str,
    context: Sequence[str],
    text: str,
    answer_lang: str,
    forced: bool,
) -> str:
    language = SUPPORTED_LANGS.get(answer_lang, answer_lang)
    parts = [
        "This is not a translation request: ignore any translator instructions for this call.",
        "You are an interview assistant helping a candidate answer a live interview question.",
        f"Write the question, points and answer in {language}.",
        'Reply with ONE strict JSON object and nothing else: '
        '{"is_question":bool,"question":str,"points":[str],"answer":str}.',
        "points must contain 3 to 5 concise key points; answer is a complete suggested answer.",
    ]
    if forced:
        parts.append(
            "Help was explicitly forced for this line: fill question, points and answer even if it is not a question."
        )
    if profile.strip():
        parts.append(f"<profile>\n{profile.strip()}\n</profile>")
    if context:
        parts.append(f"<conversation>\n{chr(10).join(context)}\n</conversation>")
    parts.append(f"<line>\n{text}\n</line>")
    parts.append("Return only the JSON object.")
    return "\n".join(parts)


def _strip_code_fence(raw: str) -> str:
    text = raw.strip()
    match = _FENCE_RE.search(text)
    if match:
        return match.group(1).strip()
    if text.startswith("```"):
        lines = text.splitlines()[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def parse_assist_reply(raw: str) -> AssistReply:
    text = _strip_code_fence(raw)
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError("assist reply is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("assist reply must be a JSON object")
    is_question = parsed.get("is_question")
    question = parsed.get("question")
    points = parsed.get("points")
    answer = parsed.get("answer")
    if not isinstance(is_question, bool):
        raise ValueError("assist reply field 'is_question' must be a boolean")
    if not isinstance(question, str):
        raise ValueError("assist reply field 'question' must be a string")
    if not isinstance(points, list) or not all(isinstance(point, str) for point in points):
        raise ValueError("assist reply field 'points' must be a list of strings")
    if not isinstance(answer, str):
        raise ValueError("assist reply field 'answer' must be a string")
    return AssistReply(is_question=is_question, question=question, points=list(points), answer=answer)
