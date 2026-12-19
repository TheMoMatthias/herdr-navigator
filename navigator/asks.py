"""Is an agent waiting on a question to you? Read from the end of its transcript.

Claude: the last AskUserQuestion tool call that has no tool result yet. Codex: the last
request_user_input call without an output; the async variant
(`request_user_input_async`, answered `{"accepted":true}` at once) stays open until your next turn.
herdr's own state (blocked) covers permission prompts; this adds the question text and its options, also for sessions running outside herdr.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from .filememo import by_file

TAIL = 400_000


@dataclass
class Question:
    text: str
    options: list[str] = field(default_factory=list)
    multi: bool = False
    more: int = 0          # further questions in the same call


def _tail_lines(path: str) -> list[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - TAIL))
            data = f.read()
    except OSError:
        return []
    lines = data.decode("utf-8", "replace").splitlines()
    return lines[1:] if size > TAIL else lines


def _claude(lines: list[str]) -> Question | None:
    asked: dict[str, dict] = {}
    order: list[str] = []
    answered: set[str] = set()
    for ln in lines:
        if "AskUserQuestion" not in ln and "tool_result" not in ln:
            continue
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        content = (rec.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for b in content:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion":
                asked[b.get("id", "")] = b.get("input") or {}
                order.append(b.get("id", ""))
            elif b.get("type") == "tool_result":
                answered.add(b.get("tool_use_id", ""))
    for qid in reversed(order):
        if qid in answered:
            return None  # the newest question was answered: nothing pending
        qs = asked[qid].get("questions") or []
        if not qs:
            return None
        q = qs[0]
        opts = [o.get("label", "") if isinstance(o, dict) else str(o) for o in q.get("options") or []]
        return Question(q.get("question", "").strip(), opts, bool(q.get("multiSelect")), len(qs) - 1)
    return None


CODEX_ASK = ("request_user_input", "request_user_input_async")


def _codex(lines: list[str]) -> Question | None:
    pending: dict[str, dict] = {}
    asynch: set[str] = set()
    for ln in lines:
        if not any(k in ln for k in ("request_user_input", "function_call_output", "task_started", "user_message")):
            continue
        try:
            p = json.loads(ln).get("payload") or {}
        except ValueError:
            continue
        if p.get("type") == "function_call" and p.get("name") in CODEX_ASK:
            try:
                args = json.loads(p.get("arguments") or "{}")
            except ValueError:
                args = {}
            pending[p.get("call_id", "")] = args
            if p["name"].endswith("_async"):
                asynch.add(p.get("call_id", ""))
        elif p.get("type") == "function_call_output":
            # the async variant answers {"accepted":true} at once: the question is still open
            if p.get("call_id", "") not in asynch:
                pending.pop(p.get("call_id", ""), None)
        elif p.get("type") in ("task_started", "user_message"):
            # your next turn means you answered (or moved on): async questions end here
            for cid in asynch:
                pending.pop(cid, None)
            asynch.clear()
    if not pending:
        return None
    args = list(pending.values())[-1]
    qs = args.get("questions") or [args]
    q = qs[0] if isinstance(qs[0], dict) else {}
    opts = [o.get("label", "") if isinstance(o, dict) else str(o) for o in q.get("options") or []]
    return Question(str(q.get("question") or q.get("prompt") or q.get("title") or "").strip(), opts, False, len(qs) - 1)


def _agy(lines: list[str]) -> Question | None:
    """Detect an unanswered ask_question tool call at the tail of an agy transcript.jsonl."""
    pending_args = None
    for raw in lines:
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        t = d.get("type", "")
        if t == "PLANNER_RESPONSE":
            for tc in d.get("tool_calls") or []:
                if isinstance(tc, dict) and tc.get("name") == "ask_question":
                    pending_args = tc.get("args") or {}
        elif t in ("USER_INPUT", "TOOL_RESPONSE", "GENERIC"):
            pending_args = None
    if not isinstance(pending_args, dict):
        return None
    qs = pending_args.get("questions")
    if isinstance(qs, str):
        try:
            qs = json.loads(qs)
        except ValueError:
            qs = []
    if not isinstance(qs, list) or not qs:
        return None
    q = qs[0] if isinstance(qs[0], dict) else {}
    opts = [o.get("label", "") if isinstance(o, dict) else str(o) for o in (q.get("options") or [])]
    return Question(str(q.get("question") or "").strip(), opts, bool(q.get("is_multi_select")), max(0, len(qs) - 1))


@by_file
def pending(cli: str, transcript: str) -> Question | None:
    if not transcript:
        return None
    lines = _tail_lines(transcript)
    if cli == "claude":
        return _claude(lines)
    if cli == "codex":
        return _codex(lines)
    if cli == "agy":
        return _agy(lines)
    return None
