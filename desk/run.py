"""One wake. The route picks the shape before the model is allowed to run."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from desk import approval, memory, world
from desk.inbox import APPROVAL_RESULT, USER_MESSAGE, event_key
from desk.llm import complete
from desk.outbox import APPROVAL, MESSAGE, put
from desk.route import REACT, REPLAY, RESUME, RULE_REMIND, SKIP, classify
from desk import archive
from desk.dosage import calc_dosage
from desk.observe import note_wake
from desk.sandbox import docker_execute, run_untrusted, stub_execute
from desk.store import new_id

SYSTEM = """你只照料老张东边这一块番茄地、这一季番茄。不要写成植保百科。
用工具：
- look_plot 看地块、天气、上次打药
- calc_dosage 用已经写好的公式算兑药
- deliver_plan 把方案发给老张；调用后这一轮结束，等批准，不要假装已经发出
- reply_to_user 给老张一句
- stay_quiet 什么都不发

叶子、浇水、打药、能不能进地，看完地块就回复，不要写脚本。
清晨检查：没有新的降温或雨水就 stay_quiet。
老张连发的几句合成一次 reply_to_user。
"""

ARCHIVE_NOTE = (
    "这一轮老张在问这几天的雨。可以调用 analyze_weather："
    "把你现写的 Python 放进临时容器，只读天气档案。不要在脚本里发送。\n"
)


def _spec(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    schema: dict = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": schema},
    }


ARCHIVE_TOOL = _spec(
    "analyze_weather",
    "提交一段现写的 Python，放进临时容器，只读天气档案。档案由控制面维护。脚本不能发送。只在老张问这几天的雨时使用。",
    {"source": {"type": "string"}},
    ["source"],
)
TOOLS = [
    _spec("look_plot", "查看这块番茄地的现状。", {}),
    _spec("calc_dosage", "按面积和稀释倍数计算用药量和兑水量。公式已经写好，在控制面里算。", {}),
    _spec(
        "deliver_plan",
        "把打药方案发给老张。第一次调用会挂起等待批准。",
        {"text": {"type": "string"}},
        ["text"],
    ),
    _spec("reply_to_user", "给老张一条可见消息。", {"text": {"type": "string"}}, ["text"]),
    _spec("stay_quiet", "结束这一轮，不给老张发消息。", {"reason": {"type": "string"}}, ["reason"]),
]


def run_batch(
    conn: sqlite3.Connection,
    data_dir: Path,
    events: list[sqlite3.Row],
    *,
    mode: str,
    now: str,
    model=None,
    sandbox_runner=None,
) -> dict:
    result = _run_batch_impl(
        conn,
        data_dir,
        events,
        mode=mode,
        now=now,
        model=model,
        sandbox_runner=sandbox_runner,
    )
    note_wake(data_dir, result, now=now)
    return result


def _run_batch_impl(
    conn: sqlite3.Connection,
    data_dir: Path,
    events: list[sqlite3.Row],
    *,
    mode: str,
    now: str,
    model=None,
    sandbox_runner=None,
) -> dict:
    route = classify(conn, data_dir, events)
    key = event_key(events)
    event_ids = [event["id"] for event in events]
    if route["shape"] == REPLAY:
        return _done(
            shape=REPLAY,
            outcome="replay",
            reason=route["reason"],
            detail=route["detail"],
            session_id=route["session_id"],
            event_ids=event_ids,
            run_id=route["run_id"],
            stored_outcome=route["stored_outcome"],
            model_calls=0,
        )
    if route["shape"] == SKIP:
        run_id = _save_run(conn, key, "none", "silent", route["reason"], now)
        conn.commit()
        return _done(
            shape=SKIP,
            outcome="silent",
            reason=route["reason"],
            detail=route["reason"],
            session_id="none",
            event_ids=event_ids,
            run_id=run_id,
            model_calls=0,
        )
    if route["shape"] == RULE_REMIND:
        return _rule_remind(conn, data_dir, route, key, event_ids, now)

    calls = {"n": 0}

    def tracked(messages, tools, *, mode):
        calls["n"] += 1
        fn = model or complete
        return fn(messages, tools, mode=mode)

    session_id = _session_id(conn, events)
    transcript = _load_transcript(conn, session_id, now)
    state = {"sandbox": None, "host_tools": []}
    runner = sandbox_runner
    if runner is None:
        runner = stub_execute if mode == "stub" else docker_execute
    archive = _asks_for_archive(events)
    if route["shape"] == RESUME:
        payload = json.loads(events[0]["payload"])
        result = _apply_saved_call(data_dir, payload)
        transcript.append(_tool_message(payload["tool_call_id"], result))
    transcript.append({"role": "user", "content": _render(events)})
    decision = _loop(
        data_dir,
        transcript,
        route=route,
        key=key,
        session_id=session_id,
        mode=mode,
        tracked=tracked,
        state=state,
        execute=runner,
        resume=route["shape"] == RESUME,
        tools=tools_for(events),
        archive=archive,
    )
    saved = _persist(
        conn,
        data_dir,
        decision,
        route=route,
        session_id=session_id,
        transcript=transcript,
        key=key,
        now=now,
    )
    saved["model_calls"] = calls["n"]
    saved["event_ids"] = event_ids
    saved["sandbox"] = state["sandbox"]
    saved["host_tools"] = list(state["host_tools"])
    return saved


def _rule_remind(conn, data_dir, route, key, event_ids, now) -> dict:
    run_id = new_id("run")
    put(
        conn,
        kind=MESSAGE,
        body=route["text"],
        idempotency_key=f"reply:{key}",
        run_id=run_id,
        now=now,
    )
    _save_run(conn, key, "rule", "message", route["text"], now, run_id=run_id)
    conn.commit()
    _remember(data_dir, route)
    return _done(
        shape=RULE_REMIND,
        outcome="message",
        reason=route["reason"],
        detail=route["text"],
        session_id="rule",
        event_ids=event_ids,
        run_id=run_id,
        model_calls=0,
    )


def _loop(
    data_dir,
    transcript,
    *,
    route,
    key,
    session_id,
    mode,
    tracked,
    state,
    execute,
    resume,
    tools,
    archive,
) -> dict:
    for _step in range(4):
        message = tracked(
            [{"role": "system", "content": _system(data_dir, archive=archive)}, *transcript],
            tools,
            mode=mode,
        )
        transcript.append(message)
        calls = message.get("tool_calls") or []
        if not calls:
            return _from_text(message.get("content") or "", route)
        for call in calls:
            name = call["function"]["name"]
            args = _parse_args(call)
            if name == "deliver_plan" and not resume:
                return _defer(session_id, key, args, call["id"])
            if name == "deliver_plan":
                result = approval.execute_send(data_dir, args.get("text", ""))
                transcript.append(_tool_message(call["id"], result))
                continue
            if name == "reply_to_user":
                return _from_reply(args.get("text") or "", route)
            if name == "stay_quiet":
                return {"outcome": "silent", "detail": args.get("reason") or "stay_quiet"}
            result = _host_tool(data_dir, name, args, state, execute, allow_archive=archive)
            transcript.append(_tool_message(call["id"], result))
    if route.get("check") == "forecast" and not route.get("pointer"):
        return {"outcome": "silent", "detail": "步数用尽，没有新风险，不发"}
    return {"outcome": "message", "detail": "这一轮没有得出回复。", "reply": "老张，这一轮我没有得出一句能发的话。"}


def _from_reply(text: str, route: dict) -> dict:
    if route.get("check") == "forecast" and not route.get("pointer"):
        return {"outcome": "silent", "detail": "没有新的降温或雨水，不投递"}
    return {"outcome": "message", "detail": text, "reply": text}


def _from_text(text: str, route: dict) -> dict:
    if route.get("check") == "forecast" or not text.strip():
        return {"outcome": "silent", "detail": "没有调用 reply_to_user，不投递"}
    return {"outcome": "message", "detail": text, "reply": text}


def _defer(session_id: str, key: str, args: dict, call_id: str) -> dict:
    approval_id = f"apr-{key}"
    text = args.get("text") or ""
    summary = f"等老张点头之后才发送。编号 {approval_id}。{text}"
    return {
        "outcome": "approval",
        "detail": summary,
        "approval": {
            "approval_id": approval_id,
            "session_id": session_id,
            "tool_name": "deliver_plan",
            "arguments": {"text": text},
            "summary": summary,
            "tool_call_id": call_id,
        },
    }


def tools_for(events: list) -> list[dict]:
    if _asks_for_archive(events):
        return [TOOLS[0], TOOLS[1], ARCHIVE_TOOL, *TOOLS[2:]]
    return list(TOOLS)


def _asks_for_archive(events: list) -> bool:
    for event in events:
        body = event["body"] or ""
        if "这几天" in body or "天气档案" in body:
            return True
    return False


def _host_tool(data_dir: Path, name: str, args: dict, state: dict, execute, *, allow_archive: bool) -> dict:
    if name == "look_plot":
        return world.snapshot(data_dir, memory.pointers(data_dir))
    if name == "calc_dosage":
        plot = world.load(data_dir)
        spray = plot["spray"]
        result = calc_dosage(plot["area_mu"], spray["dilution"], spray["water_l_per_mu"])
        state["host_tools"].append(result)
        return result
    if name == "analyze_weather":
        if not allow_archive:
            return {"error": "这一轮不问这几天的雨，不进临时容器。"}
        source = args.get("source") or ""
        if not source.strip():
            return {"error": "脚本是空的"}
        before = archive.export_text(data_dir)
        result = run_untrusted(source, before, execute=execute)
        if archive.export_text(data_dir) != before:
            raise RuntimeError("临时容器改动了控制面里的天气档案")
        state["sandbox"] = result
        return result
    return {"error": f"未知工具 {name}"}


def _apply_saved_call(data_dir: Path, payload: dict) -> dict:
    if payload["decision"] == "approve":
        return approval.execute_send(data_dir, payload["arguments"]["text"])
    return approval.deny_result()


def _persist(conn, data_dir, decision, *, route, session_id, transcript, key, now) -> dict:
    run_id = new_id("run")
    outcome = decision["outcome"]
    approval_id = None
    try:
        if outcome == "message":
            put(
                conn,
                kind=MESSAGE,
                body=decision["reply"],
                idempotency_key=f"reply:{key}",
                run_id=run_id,
                now=now,
            )
        elif outcome == "approval":
            pending = decision["approval"]
            approval_id = pending["approval_id"]
            put(
                conn,
                kind=APPROVAL,
                body=pending["summary"],
                idempotency_key=f"approval:{key}",
                run_id=run_id,
                now=now,
            )
            approval.park(
                conn,
                session_id=session_id,
                transcript=transcript,
                pending=pending,
                now=now,
            )
        if outcome != "approval":
            conn.execute(
                """
                UPDATE sessions
                SET status = 'idle', transcript = ?, pending_tool = NULL, updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(transcript, ensure_ascii=False), now, session_id),
            )
        _save_run(conn, key, session_id, outcome, decision["detail"], now, run_id=run_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    if outcome == "message" and route.get("pointer"):
        _remember(data_dir, route)
    if outcome == "approval":
        memory.update_progress(data_dir, waiting_approval=approval_id)
    elif session_id == "main":
        memory.update_progress(data_dir, waiting_approval=None)
    return _done(
        shape=route["shape"],
        outcome=outcome,
        reason=route["reason"],
        detail=decision["detail"],
        session_id=session_id,
        event_ids=[],
        run_id=run_id,
        model_calls=0,
        approval_id=approval_id,
    )


def _remember(data_dir: Path, route: dict) -> None:
    pointer = route.get("pointer")
    if pointer:
        memory.remember_told(data_dir, pointer, route.get("summary") or pointer)
        memory.update_progress(data_dir, last_notified=[pointer])


def _save_run(conn, key, session_id, outcome, detail, now, run_id=None) -> str:
    run_id = run_id or new_id("run")
    conn.execute(
        """
        INSERT INTO runs (id, event_key, session_id, outcome, detail, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (run_id, key, session_id, outcome, detail, now),
    )
    return run_id


def _done(**fields) -> dict:
    fields.setdefault("approval_id", None)
    fields.setdefault("stored_outcome", fields["outcome"])
    fields.setdefault("sandbox", None)
    fields.setdefault("host_tools", [])
    return fields


def _session_id(conn: sqlite3.Connection, events: list[sqlite3.Row]) -> str:
    kind = events[0]["kind"]
    if kind == APPROVAL_RESULT:
        return json.loads(events[0]["payload"])["session_id"]
    if kind == USER_MESSAGE:
        row = conn.execute("SELECT status FROM sessions WHERE id = 'main'").fetchone()
        if row and row["status"] == "awaiting_approval":
            return "side"
        return "main"
    return "check-" + events[0]["id"]


def _load_transcript(conn: sqlite3.Connection, session_id: str, now: str) -> list:
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        conn.execute(
            """
            INSERT INTO sessions (id, status, transcript, pending_tool, updated_at)
            VALUES (?, 'idle', '[]', NULL, ?)
            """,
            (session_id, now),
        )
        conn.commit()
        return []
    return json.loads(row["transcript"])


def _render(events: list[sqlite3.Row]) -> str:
    payload = json.loads(events[0]["payload"] or "{}")
    lines = [f"kind={events[0]['kind']}"]
    if payload.get("check"):
        lines.append(f"check={payload['check']}")
    if len(events) == 1:
        lines.append(events[0]["body"])
    else:
        lines.append("同一批消息，请只回复一次：")
        for index, event in enumerate(events, start=1):
            lines.append(f"{index}. {event['body']}")
    return "\n".join(lines)


def _system(data_dir: Path, *, archive: bool) -> str:
    note = ARCHIVE_NOTE if archive else ""
    return SYSTEM + "\n" + note + "\n" + memory.load_text(data_dir)


def _parse_args(call: dict) -> dict:
    raw = call["function"].get("arguments") or {}
    if isinstance(raw, dict):
        return raw
    return json.loads(raw)


def _tool_message(call_id: str, payload: dict) -> dict:
    return {
        "role": "tool",
        "tool_call_id": call_id,
        "content": json.dumps(payload, ensure_ascii=False),
    }
