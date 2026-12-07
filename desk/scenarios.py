"""Eight stories about 老张's tomato plot. The mechanism is named after the story."""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from desk import memory, world
from desk.inbox import USER_MESSAGE, ack, claim_batch, counts, enqueue, get_event
from desk.outbox import MESSAGE, by_kind
from desk.store import plus, prepare, utc_now
from desk.timer import arm_followup, arm_schedule, list_timers, tick
from desk.words import OUTCOME, SHAPE, STATUS, label
from desk.worker import acquire, release, work_once
from desk.run import run_batch

ROOT = Path(__file__).resolve().parents[1]


class DemoFailure(RuntimeError):
    pass


def scenario_burst(data_dir: Path, *, mode: str = "stub", model=None) -> dict:
    _header("场景 A  老张连发三句，合成一次回复")
    conn = _fresh(data_dir, _plot())
    now = utc_now()
    for text in ("叶子看着发黄", "要不要浇水", "剩下的那瓶药还能不能用"):
        enqueue(conn, kind=USER_MESSAGE, body=text, now=now)
    print("老张先说了三句。控制面还没醒，所以还没开始想。")
    if not acquire(conn, "burst", now, 30):
        raise DemoFailure("拿不到 worker 锁")
    try:
        batch = claim_batch(conn, now=now, lease_seconds=30)
        late_id, _ = enqueue(
            conn,
            kind=USER_MESSAGE,
            body="明天早上能进地打药吗？",
            now=plus(now, 1),
        )
        print(f"醒来后先把已经排在前面的 {len(batch)} 句领走，再决定要不要推理：")
        for row in batch:
            print(f"  {row['body']}")
        print("「明天早上能进地打药吗？」是领走之后才到的，所以还停在待办里。")
        expect(len(batch) == 3, "三句应并成一批")
        expect(late_id not in [row["id"] for row in batch], "后到的消息不能折进这一轮")
        outcome = run_batch(conn, data_dir, batch, mode=mode, now=now, model=model)
        ack(conn, [row["id"] for row in batch])
    finally:
        release(conn, now)
    _show(outcome)
    first = by_kind(conn, MESSAGE)
    print(f"  {first[0]['body']}")
    second = work_once(conn, data_dir, mode=mode, model=model)
    print("后到的那句单独成一轮，回答的是能不能进地打药。")
    _show(second)
    visible = by_kind(conn, MESSAGE)
    print(f"  {visible[-1]['body']}")
    print("要看的：先到的三句合成一条回复。后到的那句问的是明天能不能进地，单独回答。")
    expect(outcome["shape"] == "react", "连发的消息需要推理")
    expect(len(first) == 1, "三句只应有一条回复")
    expect("叶子发黄" in first[0]["body"] and "那瓶" in first[0]["body"], "回复要盖住这三句")
    expect(second["event_ids"] == [late_id], "后到的消息应单独成一轮")
    expect("明天早上" in visible[-1]["body"] and "别进地" in visible[-1]["body"], "后到的回复要回答能不能进地")
    conn.close()
    return {"batched": 3, "messages": 2}


def scenario_quiet(data_dir: Path, *, mode: str = "stub", model=None) -> dict:
    _header("场景 B  清晨看了一眼，没有新风险，不说话")
    conn = _fresh(data_dir, _plot())
    now = utc_now()
    arm_schedule(
        conn,
        note="清晨看天气和这块番茄地",
        due_at=now,
        every_seconds=24 * 3600,
        check="forecast",
    )
    fired = tick(conn, now=now)
    timer = list_timers(conn)[0]
    print("每天清晨看一次。这一次到点了，下一次还排在明天。今夜不降温，也没有雨。")
    print(f"到点写成待办 {len(fired)} 条。下一次到期 {timer['due_at']}。")
    expect(len(fired) == 1 and fired[0]["created"] is True, "到点的清晨检查应写成一条待办")
    expect(timer["kind"] == "schedule" and timer["status"] == "armed", "周期性检查还应留着")
    expect(timer["due_at"] > now, "下一次清晨检查应还没到")
    outcome = work_once(conn, data_dir, mode=mode, model=model)
    _show(outcome)
    visible = by_kind(conn, MESSAGE)
    print(f"给老张的消息 {len(visible)} 条。")
    print("要看的：醒了，看了，决定不说话。定时提醒还在，下一次清晨再看。")
    expect(outcome["shape"] == "react", "无风险的早检仍可以走一轮")
    expect(outcome["model_calls"] >= 1, "这一轮允许调用模型来决定不发")
    expect(outcome["outcome"] == "silent", "没有新风险就不应发消息")
    expect(visible == [], "不应有要发给老张的话")
    conn.close()
    return {"messages": 0, "model_calls": outcome["model_calls"]}


def scenario_notify(data_dir: Path, *, mode: str = "stub", model=None) -> dict:
    _header("场景 C  今夜降温会碰到已经打上的药，只说一次")
    conn = _fresh(data_dir, _plot(frost=True, low_c=8, forecast_id="cool-night"))
    now = utc_now()
    arm_schedule(
        conn,
        note="看夜里会不会降温",
        due_at=now,
        every_seconds=24 * 3600,
        check="forecast",
    )
    first_fire = tick(conn, now=now)
    expect(len(first_fire) == 1 and first_fire[0]["created"] is True, "第一次到点应写成待办")
    first = work_once(conn, data_dir, mode=mode, model=model)
    told = memory.pointers(data_dir)
    _show(first)
    print(f"  {by_kind(conn, MESSAGE)[0]['body']}")
    print("已经记住：今夜降温说过了。")
    second_fire = tick(conn, now=plus(now, 24 * 3600))
    expect(len(second_fire) == 1 and second_fire[0]["created"] is True, "下一次到点还应写成待办")
    second = work_once(conn, data_dir, mode=mode, model=model)
    timer = list_timers(conn)[0]
    _show(second)
    print(f"周期性检查还在，下一次到期 {timer['due_at']}。")
    print("要看的：第一次告诉老张。同一场降温再到期，不必再处理，不再发。定时提醒还留着。")
    expect(timer["status"] == "armed" and timer["due_at"] > plus(now, 24 * 3600), "下一次检查应还排着")
    expect(first["outcome"] == "message", "新的降温应该告诉老张")
    expect("forecast:cool-night" in told, "应记下预报指针")
    expect(second["shape"] == "skip", "同一预报应分流为 skip")
    expect(second["model_calls"] == 0, "重复预报不应再叫模型")
    expect(len(by_kind(conn, MESSAGE)) == 1, "不应发第二遍")
    conn.close()
    return {"messages": 1, "told": sorted(told)}


def scenario_defer(
    data_dir: Path, *, mode: str = "stub", model=None, decision: str = "approve"
) -> dict:
    title = "场景 D  打药方案先挂起；等的时候先回答能不能浇水"
    if decision != "approve":
        title = "场景 D  老张拒绝这个打药方案"
    _header(title)
    conn = _fresh(data_dir, _plot())
    enqueue(conn, kind=USER_MESSAGE, body="给这块番茄地出一个打药方案", now=utc_now())
    parked = work_once(conn, data_dir, mode=mode, model=model)
    _show(parked)
    print("方案还在待批准里。药没有发出去。")
    main = conn.execute("SELECT status FROM sessions WHERE id = 'main'").fetchone()
    dosage = next((item for item in parked.get("host_tools") or [] if item.get("name") == "calc_dosage"), None)
    expect(parked.get("sandbox") is None, "写好的兑药公式不进沙箱")
    expect(dosage is not None and dosage.get("where") == "host", "兑药应在控制面里算")
    expect(dosage.get("product_ml") == 40.0 and dosage.get("water_l") == 60.0, "2 亩、1500 倍、每亩 30 升水，用药 40 毫升、兑水 60 升")
    print(f"控制面按写好的公式算出用药 {dosage['product_ml']} 毫升、兑水 {dosage['water_l']} 升。")
    expect(parked["outcome"] == "approval", "打药方案必须挂起")
    expect(main["status"] == "awaiting_approval", "session 应停在待批准")
    expect(world.delivered(data_dir) == [], "挂起时不应已经送达")

    enqueue(conn, kind=USER_MESSAGE, body="今天下午能浇水吗", now=utc_now())
    side = work_once(conn, data_dir, mode=mode, model=model)
    main = conn.execute("SELECT status FROM sessions WHERE id = 'main'").fetchone()
    print("他还在等批准，先问下午能不能浇水。")
    _show(side)
    print(f"  {side['detail']}")
    print("原来的打药方案还在等老张点头。")
    expect(side["session_id"] == "side", "浇水问题应走旁边的 session")
    expect("先别浇" in side["detail"], "应先回答浇水")
    expect(main["status"] == "awaiting_approval", "旁路问题不能清掉挂起的方案")

    from desk.approval import enqueue_decision

    enqueue_decision(conn, approval_id=parked["approval_id"], decision=decision, now=utc_now())
    print("点头或拒绝会写成一条新的待办，不会当场把药发出去。")
    resumed = work_once(conn, data_dir, mode=mode, model=model)
    sent = world.delivered(data_dir)
    leaked = _leaked(conn, data_dir)
    _show(resumed)
    print(f"  {resumed['detail']}")
    print(f"送达 {len(sent)} 条。凭据出现在记录里：{'是' if leaked else '否'}")
    if decision == "approve":
        print("要看的：先回答浇水，再凭批准把方案送出。发送发生在恢复那一轮的最前面。")
        expect(len(sent) == 1, "批准后应送达一次")
        expect("已经发给你" in resumed["detail"], "恢复后的那句应说已经发出")
    else:
        print("要看的：拒绝同样是新的一轮。控制面不发送。")
        expect(sent == [], "拒绝后不应送达")
        expect("没有发出去" in resumed["detail"], "应告诉老张没有发出")
    expect(resumed["shape"] == "resume", "批准事件应走 resume")
    expect(not leaked, "凭据不能进入 session 或送达正文")
    conn.close()
    return {"delivered": len(sent), "leaked": leaked}


def scenario_crash(data_dir: Path, *, mode: str = "stub", model=None) -> dict:
    _header("场景 E  降温提醒写到一半进程死了，不能送两次")
    conn = _fresh(data_dir, _plot(frost=True, low_c=8, forecast_id="cool-night"))
    first_id, _ = enqueue(conn, kind=USER_MESSAGE, body="今晚降温的事，提醒我一声", now=utc_now())
    conn.close()
    print("第一次：这件事已经领走，还没开始想，进程就退出了。")
    crashed = _cli(
        data_dir,
        ["work", "--once", _mode_flag(mode), "--lease-seconds", "0", "--crash-after", "after_lease"],
        hard_crash=True,
    )
    _show_proc(crashed)
    expect(crashed.returncode == 75, "崩溃应以 75 退出")
    conn = prepare(data_dir)
    print(f"待办里这条仍是{label(STATUS, get_event(conn, first_id)['status'])}，提醒没有丢。")
    expect(get_event(conn, first_id)["status"] != "done", "未 ack 的事件不能算完成")
    conn.close()
    recovered = _cli(data_dir, ["work", "--once", _mode_flag(mode)])
    _show_proc(recovered)
    conn = prepare(data_dir)
    expect(get_event(conn, first_id)["status"] == "done", "重新醒来应完成同一条")
    expect(len(by_kind(conn, MESSAGE)) == 1, "补跑应只产生一条提醒")

    second_id, _ = enqueue(conn, kind=USER_MESSAGE, body="明天先别打第二遍，这句送到就行", now=utc_now())
    conn.close()
    print("第二次：这句话已经写好要发给老张，还没标记完成，进程就退出了。")
    crashed = _cli(
        data_dir,
        ["work", "--once", _mode_flag(mode), "--lease-seconds", "0", "--crash-after", "after_effect"],
        hard_crash=True,
    )
    _show_proc(crashed)
    expect(crashed.returncode == 75, "第二次崩溃也应退出 75")
    conn = prepare(data_dir)
    expect(get_event(conn, second_id)["status"] != "done", "未 ack 不能算完成")
    expect(len(by_kind(conn, MESSAGE)) == 2, "崩溃前应已经写下第二条")
    conn.close()
    print("重新醒来，领回同一条。")
    recovered = _cli(data_dir, ["work", "--once", _mode_flag(mode)])
    _show_proc(recovered)
    conn = prepare(data_dir)
    copies = conn.execute(
        "SELECT COUNT(*) AS n FROM outbox WHERE idempotency_key = ?",
        (f"reply:{second_id}",),
    ).fetchone()["n"]
    print(f"这句要发给老张的话只有 {copies} 条。")
    print("要看的：没做完的待办还在；同一句不会因为重试再送一遍。")
    expect(get_event(conn, second_id)["status"] == "done", "重试后应完成同一条")
    expect(copies == 1, "同一条事件只能有一行回复")
    expect(len(by_kind(conn, MESSAGE)) == 2, "两条提醒各一次，不能变成三条")
    conn.close()
    return {"messages": 2}


def scenario_timer(data_dir: Path, *, mode: str = "stub", model=None) -> dict:
    _header("场景 F  安全间隔没到就不动；到了才提醒")
    now = utc_now()
    safe_after = plus(now, 48 * 3600)
    conn = _fresh(data_dir, _plot(safe_after=safe_after))
    arm_followup(conn, note="番茄地安全间隔", due_at=safe_after, check="safety")
    early = tick(conn, now=now)
    print("药已经打上。安全间隔是 48 小时，不是几秒。")
    print(f"现在看一次定时提醒：写成待办 {len(early)} 条。待办 { _count_text(counts(conn)) }。")
    expect(early == [], "间隔没到，tick 不能把事件写进 inbox")
    fired = tick(conn, now=plus(safe_after, 60))
    again = tick(conn, now=plus(safe_after, 120))
    timer = list_timers(conn)[0]
    print(f"把时钟拨过安全间隔。第一次写成待办 {len(fired)} 条，再看一次写成 {len(again)} 条。")
    print(f"这则一次性提醒现在是{label(STATUS, timer['status'])}。")
    expect(len(fired) == 1 and fired[0]["created"] is True, "到期应写一条")
    expect(again == [], "同一次到期不能写两遍")
    expect(timer["status"] == "done", "follow-up 触发后应结束")
    reminded = work_once(conn, data_dir, mode=mode, model=model)
    _show(reminded)
    print(f"  {reminded['detail']}")
    told = memory.pointers(data_dir)
    expect(reminded["shape"] == "rule_remind", "到期提醒应是规则，不是推理")
    expect(reminded["model_calls"] == 0, "安全间隔到期不应调用模型")
    expect("safety:spray-1" in told, "应记下这次安全间隔已经告诉过")
    again_at = utc_now()
    arm_followup(
        conn,
        note="地里没有新变化，再看一次安全间隔",
        due_at=plus(again_at, -1),
        check="safety",
    )
    recheck = tick(conn, now=again_at)
    expect(len(recheck) == 1 and recheck[0]["created"] is True, "再看一次也应先由定时提醒写成待办")
    quiet = work_once(conn, data_dir, mode=mode, model=model)
    print("同一块地没有新变化，再来一次检查。")
    _show(quiet)
    print("要看的：没到点，待办是空的。到点按规则提醒一次，不叫模型。再说一次，地里没有新变化，不必再处理。")
    expect(quiet["shape"] == "skip", "已经告诉过就应跳过")
    expect(quiet["model_calls"] == 0, "跳过时不能调用模型")
    expect(len(by_kind(conn, MESSAGE)) == 1, "不应再提醒一遍")
    conn.close()
    return {"messages": 1, "model_calls": 0}


def scenario_nomodel(data_dir: Path, *, mode: str = "stub", model=None) -> dict:
    _header("场景 G  降温说过了，定时器再响也不叫模型")
    conn = _fresh(data_dir, _plot(frost=True, low_c=8, forecast_id="cool-night"))
    memory.remember_told(data_dir, "forecast:cool-night", "已告诉老张：今夜降温")
    arm_followup(
        conn,
        note="再看一眼今夜降温",
        due_at=plus(utc_now(), -60),
        check="forecast",
    )
    fired = tick(conn, now=utc_now())
    print("今夜降温已经告诉过老张，预报没有变。")
    print(f"一次性提醒到点，写成待办 {len(fired)} 条。事情没有丢，但接下来不必再推理。")
    expect(len(fired) == 1, "到期的定时器应写入 inbox")
    outcome = work_once(conn, data_dir, mode=mode, model=model)
    _show(outcome)
    visible = by_kind(conn, MESSAGE)
    print(f"待办已完成 {counts(conn)['done']} 条。新消息 {len(visible)} 条。叫了模型 {outcome['model_calls']} 次。")
    print("要看的：到点的提醒写进待办。处理时看见同一场降温，不必再处理。叫模型的次数是 0。")
    expect(outcome["shape"] == "skip", "重复预报应 skip")
    expect(outcome["model_calls"] == 0, "这一轮不能调用模型")
    expect(visible == [], "不应再发一遍降温提醒")
    expect(counts(conn)["done"] == 1, "事件应被 ack，而不是丢弃")
    conn.close()
    return {"model_calls": 0, "messages": 0, "shape": "skip"}


def scenario_sandbox(data_dir: Path, *, mode: str = "stub", model=None) -> dict:
    _header("场景 H  今天的雨记在控制面里，模型写的脚本进临时容器")
    from desk import archive

    conn = _fresh(data_dir, _plot())
    os.environ.setdefault("DESK_OUTBOUND_TOKEN", "host-only-send-token")
    archive.seed(
        data_dir,
        [
            {"date": "2026-12-01", "low_c": 14, "rain_mm": 0, "frost": False},
            {"date": "2026-12-02", "low_c": 9, "rain_mm": 6, "frost": False},
            {"date": "2026-12-03", "low_c": 7, "rain_mm": 18, "frost": True},
            {"date": "2026-12-04", "low_c": 11, "rain_mm": 4, "frost": False},
        ],
    )
    now = utc_now()
    due = plus(now, 3600)
    today = {"date": "2026-12-06", "low_c": 8, "rain_mm": 12, "frost": False}
    arm_followup(conn, note="记下今天的雨", due_at=due, actual=today)
    early = tick(conn, now=now)
    print("天气服务只能查今天和未来 7 天。没到点之前，档案里还是已经记下的 4 天。")
    expect(early == [], "没到点不能把今天写入档案")
    expect(len(archive.read_rows(data_dir)) == 4, "过去几天应先记在控制面里")
    fired = tick(conn, now=plus(due, 1))
    rows = archive.read_rows(data_dir)
    print(f"到点之后，控制面把今天补进档案。新待办 {counts(conn)['pending']} 条。档案 {len(rows)} 天。")
    expect(len(fired) == 1 and fired[0]["archived"] is True and fired[0]["created"] is False, "记实况不进推理")
    expect(counts(conn)["pending"] == 0, "档案追加不应制造 inbox 事件")
    expect(len(rows) == 5 and rows[-1]["date"] == "2026-12-06", "今天的雨应补在档案末尾")
    before = archive.export_text(data_dir)
    enqueue(conn, kind=USER_MESSAGE, body="看看这几天的雨，这块地还要不要进。", now=utc_now())
    print("老张要的是这几天的雨。模型当场写脚本。控制面只交出档案的只读副本。")
    outcome = work_once(conn, data_dir, mode=mode, model=model)
    sandbox = outcome["sandbox"] or {}
    env_keys = sandbox.get("env_keys") or []
    _show(outcome)
    print(
        f"算完交回：{sandbox.get('days')} 天，下雨 {sandbox.get('rainy_days')} 天，"
        f"累计 {sandbox.get('rain_mm')} 毫米。"
        + ("这次没有启动真正的容器。" if sandbox.get("runner") == "stub" else "这次是在临时容器里算的。")
    )
    print(f"临时容器只看见这些环境：{env_keys}。没有网络。")
    token_seen = "DESK_OUTBOUND_TOKEN" in env_keys
    key_seen = "OPENAI_API_KEY" in env_keys
    print(
        "其中有发送凭据："
        + ("有" if token_seen else "没有")
        + "；有模型密钥："
        + ("有" if key_seen else "没有")
    )
    messages = by_kind(conn, MESSAGE)
    print(f"要发给老张的话 {len(messages)} 条。打药方案送出 {len(world.delivered(data_dir))} 条。")
    if messages:
        print(f"  {messages[-1]['body']}")
    expect(outcome["shape"] == "react", "分析这一轮需要推理")
    expect(outcome.get("host_tools") == [], "这段脚本不是控制面里写好的公式")
    expect(sandbox.get("script_from") == "model", "脚本应是模型交出来的")
    expect(sandbox.get("runner") == ("stub" if mode == "stub" else "docker"), "执行器应跟模式一致")
    expect(sandbox.get("network") == "none", "容器不应有网络")
    expect(sandbox.get("read_only") is True, "档案副本应只读")
    expect(sandbox.get("rainy_days") == 4 and sandbox.get("rain_mm") == 40.0, "四天下雨，累计 40 毫米")
    expect(sandbox.get("days") == 5, "应算上控制面刚补上的今天")
    expect(not token_seen and not key_seen and not sandbox.get("credentials_present"), "沙箱环境不能带凭据")
    expect(archive.export_text(data_dir) == before, "临时容器不能改控制面里的档案")
    expect(world.delivered(data_dir) == [], "分析结果不是喷药发送")
    expect(len(messages) == 1 and "下雨 4 天" in messages[0]["body"], "话由控制面写给老张")
    expect(not _leaked(conn, data_dir), "凭据不能出现在记录里")
    print("要看的：今天的雨是控制面到点后记下来的。模型写的脚本在临时容器里算完就丢掉。话是控制面说的。")
    conn.close()
    return {
        "runner": sandbox.get("runner"),
        "env_keys": env_keys,
        "rainy_days": sandbox.get("rainy_days"),
        "rain_mm": sandbox.get("rain_mm"),
        "days": sandbox.get("days"),
        "delivered": 0,
        "messages": len(messages),
    }


SCENARIOS = {
    "burst": scenario_burst,
    "quiet": scenario_quiet,
    "notify": scenario_notify,
    "defer": scenario_defer,
    "crash": scenario_crash,
    "timer": scenario_timer,
    "nomodel": scenario_nomodel,
    "sandbox": scenario_sandbox,
}


def _plot(
    *,
    frost: bool = False,
    low_c: int = 16,
    forecast_id: str = "calm-morning",
    rain: bool = False,
    safe_after: str | None = None,
) -> dict:
    plot = world.default_plot()
    plot["weather"] = {
        "forecast_id": forecast_id,
        "low_c": low_c,
        "frost_risk": frost,
        "rain": rain,
    }
    if safe_after:
        plot["spray"]["safe_after"] = safe_after
    return plot


def _fresh(data_dir: Path, plot: dict) -> sqlite3.Connection:
    if data_dir.exists():
        shutil.rmtree(data_dir)
    conn = prepare(data_dir)
    world.write(data_dir, plot)
    memory.seed(data_dir, overwrite=True)
    return conn


def _header(title: str) -> None:
    print()
    print(title)


def _count_text(found: dict) -> str:
    return f"待处理 {found['pending']}，处理中 {found['leased']}，已完成 {found['done']}"


def _mode_flag(mode: str) -> str:
    return "--live" if mode == "live" else "--stub"


def _show(outcome: dict | None) -> None:
    if outcome is None:
        print("没有待处理的事")
        return
    print(
        f"怎么处理：{label(SHAPE, outcome.get('shape'))}。{outcome.get('reason', '')}。"
        f"叫了模型 {outcome.get('model_calls')} 次。结果：{label(OUTCOME, outcome.get('outcome'))}。"
    )


def expect(cond: bool, message: str) -> None:
    if not cond:
        print(f"不符合预期：{message}")
        raise DemoFailure(message)


def _leaked(conn: sqlite3.Connection, data_dir: Path) -> bool:
    chunks = [memory.load_text(data_dir)]
    delivered = data_dir / "world" / "delivered.json"
    if delivered.exists():
        chunks.append(delivered.read_text(encoding="utf-8"))
    for row in conn.execute("SELECT transcript, pending_tool FROM sessions"):
        chunks.append(row["transcript"] or "")
        chunks.append(row["pending_tool"] or "")
    for row in conn.execute("SELECT body FROM outbox"):
        chunks.append(row["body"] or "")
    for extra in (data_dir / "observe.jsonl", data_dir / "world" / "weather.jsonl"):
        if extra.exists():
            chunks.append(extra.read_text(encoding="utf-8"))
    blob = "\n".join(chunks)
    secret = os.environ.get("DESK_OUTBOUND_TOKEN", "").strip()
    if "local-sim-token" in blob:
        return True
    if secret and secret in blob:
        return True
    return False


def _cli(data_dir: Path, args: list[str], *, hard_crash: bool = False) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["DESK_DATA_DIR"] = str(data_dir)
    env["DESK_HARD_CRASH"] = "1" if hard_crash else "0"
    if "--stub" in args:
        env["OPENAI_API_KEY"] = ""
    return subprocess.run(
        [sys.executable, "-m", "desk", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def _show_proc(proc: subprocess.CompletedProcess) -> None:
    text = (proc.stdout or "").rstrip()
    if text:
        print(text)
    if proc.returncode not in (0, 75) and proc.stderr:
        print(proc.stderr.rstrip())
