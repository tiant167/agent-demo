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
from desk.timer import arm_followup, list_timers, tick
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
    print("老张三句话已经在 inbox 里。这时还没有 run。")
    if not acquire(conn, "burst", now, 30):
        raise DemoFailure("拿不到 worker 锁")
    try:
        batch = claim_batch(conn, now=now, lease_seconds=30)
        late_id, _ = enqueue(
            conn,
            kind=USER_MESSAGE,
            body="这句是领取之后才到的，单独回我。",
            now=utc_now(),
        )
        print(f"醒来后先领取，不是先推理。这一批 {len(batch)} 条：")
        for row in batch:
            print(f"  {row['body']}")
        print("领取之后才到的那句仍是 pending。")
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
    print("后到的那句单独成下一轮。")
    _show(second)
    visible = by_kind(conn, MESSAGE)
    print(f"  {visible[-1]['body']}")
    print("要看的：醒之前的三句是一次 run、一条回复。领取之后才到的，排队。")
    expect(outcome["shape"] == "react", "连发的消息走 react")
    expect(len(first) == 1, "三句只应有一条回复")
    expect("叶子发黄" in first[0]["body"] and "那瓶" in first[0]["body"], "回复要盖住这三句")
    expect(second["event_ids"] == [late_id], "后到的消息应单独成一轮")
    expect("下一轮" in visible[-1]["body"], "下一轮要标明自己不是上一批")
    conn.close()
    return {"batched": 3, "messages": 2}


def scenario_quiet(data_dir: Path, *, mode: str = "stub", model=None) -> dict:
    _header("场景 B  清晨看了一眼，没有新风险，不说话")
    conn = _fresh(data_dir, _plot())
    enqueue(
        conn,
        kind="schedule_due",
        body="清晨看天气和这块番茄地",
        payload={"check": "forecast"},
        now=utc_now(),
    )
    print("早检进了 inbox。今夜不降温，也没有雨。")
    outcome = work_once(conn, data_dir, mode=mode, model=model)
    _show(outcome)
    visible = by_kind(conn, MESSAGE)
    print(f"给老张的消息 {len(visible)} 条。")
    print("要看的：run 可以发生，但 outbox 不增加。这是看完之后不发，不是没醒。")
    expect(outcome["shape"] == "react", "无风险的早检仍可以走一轮")
    expect(outcome["model_calls"] >= 1, "这一轮允许调用模型来决定不发")
    expect(outcome["outcome"] == "silent", "没有新风险就不应发消息")
    expect(visible == [], "outbox 不应有用户消息")
    conn.close()
    return {"messages": 0, "model_calls": outcome["model_calls"]}


def scenario_notify(data_dir: Path, *, mode: str = "stub", model=None) -> dict:
    _header("场景 C  今夜降温会碰到已经打上的药，只说一次")
    conn = _fresh(data_dir, _plot(frost=True, low_c=8, forecast_id="cool-night"))
    enqueue(
        conn,
        kind="schedule_due",
        body="今夜降温，看已经打上的药",
        payload={"check": "forecast"},
        now=utc_now(),
    )
    first = work_once(conn, data_dir, mode=mode, model=model)
    told = memory.pointers(data_dir)
    _show(first)
    print(f"  {by_kind(conn, MESSAGE)[0]['body']}")
    print(f"记忆里只留下 {sorted(told)}。")
    enqueue(
        conn,
        kind="schedule_due",
        body="同一场降温再看一次",
        payload={"check": "forecast"},
        now=utc_now(),
    )
    second = work_once(conn, data_dir, mode=mode, model=model)
    _show(second)
    print("要看的：第一次告诉老张。同一预报再来，分流直接跳过，不再发。")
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
    expect(parked["outcome"] == "approval", "打药方案必须挂起")
    expect(main["status"] == "awaiting_approval", "session 应停在待批准")
    expect(world.delivered(data_dir) == [], "挂起时不应已经送达")

    enqueue(conn, kind=USER_MESSAGE, body="今天下午能浇水吗", now=utc_now())
    side = work_once(conn, data_dir, mode=mode, model=model)
    main = conn.execute("SELECT status FROM sessions WHERE id = 'main'").fetchone()
    print("他还在等批准，先问下午能不能浇水。")
    _show(side)
    print(f"  {side['detail']}")
    print(f"main 仍是 {main['status']}。")
    expect(side["session_id"] == "side", "浇水问题应走旁边的 session")
    expect("先别浇" in side["detail"], "应先回答浇水")
    expect(main["status"] == "awaiting_approval", "旁路问题不能清掉挂起的方案")

    from desk.approval import enqueue_decision

    enqueue_decision(conn, approval_id=parked["approval_id"], decision=decision, now=utc_now())
    print("批准或拒绝是一条新的 inbox 事件。")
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
        print("要看的：拒绝同样是新的一轮。宿主不发送。")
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
    print("第一次：事件领走了，模型还没跑，进程退出。")
    crashed = _cli(
        data_dir,
        ["work", "--once", "--stub", "--lease-seconds", "0", "--crash-after", "after_lease"],
        hard_crash=True,
    )
    _show_proc(crashed)
    expect(crashed.returncode == 75, "崩溃应以 75 退出")
    conn = prepare(data_dir)
    print(f"inbox 里这条仍是 {get_event(conn, first_id)['status']}，提醒没有丢。")
    expect(get_event(conn, first_id)["status"] != "done", "未 ack 的事件不能算完成")
    conn.close()
    recovered = _cli(data_dir, ["work", "--once", "--stub"])
    _show_proc(recovered)
    conn = prepare(data_dir)
    expect(get_event(conn, first_id)["status"] == "done", "新 worker 应完成同一条")
    expect(len(by_kind(conn, MESSAGE)) == 1, "补跑应只产生一条提醒")

    second_id, _ = enqueue(conn, kind=USER_MESSAGE, body="明天先别打第二遍，这句送到就行", now=utc_now())
    conn.close()
    print("第二次：这句话已经进了 outbox，ack 之前进程退出。")
    crashed = _cli(
        data_dir,
        ["work", "--once", "--stub", "--lease-seconds", "0", "--crash-after", "after_effect"],
        hard_crash=True,
    )
    _show_proc(crashed)
    expect(crashed.returncode == 75, "第二次崩溃也应退出 75")
    conn = prepare(data_dir)
    expect(get_event(conn, second_id)["status"] != "done", "未 ack 不能算完成")
    expect(len(by_kind(conn, MESSAGE)) == 2, "崩溃前应已经写下第二条")
    conn.close()
    print("新 worker 领回同一条。")
    recovered = _cli(data_dir, ["work", "--once", "--stub"])
    _show_proc(recovered)
    conn = prepare(data_dir)
    copies = conn.execute(
        "SELECT COUNT(*) AS n FROM outbox WHERE idempotency_key = ?",
        (f"reply:{second_id}",),
    ).fetchone()["n"]
    print(f"这条提醒的 outbox 行数是 {copies}。")
    print("要看的：事件还在 inbox 里；同一条提醒不会因为重试送出第二遍。")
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
    print(f"现在 tick：写入 {len(early)} 条。inbox {counts(conn)}。")
    expect(early == [], "间隔没到，tick 不能把事件写进 inbox")
    fired = tick(conn, now=plus(safe_after, 60))
    again = tick(conn, now=plus(safe_after, 120))
    timer = list_timers(conn)[0]
    print(f"把时钟拨过安全间隔。tick 写入 {len(fired)} 条，再 tick 写入 {len(again)} 条。")
    print(f"follow-up 状态={timer['status']}。")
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
    enqueue(
        conn,
        kind="followup_due",
        body="地里没有新变化，再看一次安全间隔",
        payload={"check": "safety"},
        now=utc_now(),
    )
    quiet = work_once(conn, data_dir, mode=mode, model=model)
    print("同一块地没有新变化，再来一次检查。")
    _show(quiet)
    print("要看的：没到点 inbox 是空的；到点用规则提醒一次；说过了就跳过。")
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
    print("预报仍是 cool-night，记忆里已经有 forecast:cool-night。")
    print(f"定时器到期，tick 写入 {len(fired)} 条。事件没有丢，但接下来不该推理。")
    expect(len(fired) == 1, "到期的定时器应写入 inbox")
    outcome = work_once(conn, data_dir, mode=mode, model=model)
    _show(outcome)
    visible = by_kind(conn, MESSAGE)
    print(f"inbox 已完成 {counts(conn)['done']} 条。新消息 {len(visible)} 条。模型调用 {outcome['model_calls']}。")
    print("要看的：定时器把事件送进 inbox；分流看见同一场预报，直接结束。模型调用次数是 0。")
    expect(outcome["shape"] == "skip", "重复预报应 skip")
    expect(outcome["model_calls"] == 0, "这一轮不能调用模型")
    expect(visible == [], "不应再发一遍降温提醒")
    expect(counts(conn)["done"] == 1, "事件应被 ack，而不是丢弃")
    conn.close()
    return {"model_calls": 0, "messages": 0, "shape": "skip"}


def scenario_sandbox(data_dir: Path, *, mode: str = "stub", model=None) -> dict:
    _header("场景 H  兑药在沙箱里算，发给老张仍要批准")
    conn = _fresh(data_dir, _plot())
    os.environ.setdefault("DESK_OUTBOUND_TOKEN", "host-only-send-token")
    enqueue(
        conn,
        kind=USER_MESSAGE,
        body="这块地按面积算一下剩下的那瓶怎么兑？兑完的方案发给我。",
        now=utc_now(),
    )
    print("老张要的是这块 2 亩番茄地的兑水量。计算可以跑，发送不行。")
    parked = work_once(conn, data_dir, mode=mode, model=model)
    sandbox = parked["sandbox"] or {}
    env_keys = sandbox.get("env_keys") or []
    _show(parked)
    print(
        f"沙箱结果：{sandbox.get('area_mu')} 亩，稀释 {sandbox.get('dilution')} 倍，"
        f"用药 {sandbox.get('product_ml')} 毫升，兑水 {sandbox.get('water_l')} 升。"
    )
    print(f"沙箱看见的环境变量：{env_keys}")
    token_seen = "DESK_OUTBOUND_TOKEN" in env_keys
    key_seen = "OPENAI_API_KEY" in env_keys
    print(f"其中有发送凭据：{token_seen}；有模型密钥：{key_seen}")
    print(f"送达记录 {len(world.delivered(data_dir))} 条。方案停在批准 {parked['approval_id']}。")
    expect(parked["sandbox"], "应在沙箱里算出用量")
    expect(sandbox.get("product_ml") == 40.0, "2 亩、1500 倍、每亩 30 升水，用药应为 40 毫升")
    expect(sandbox.get("water_l") == 60.0, "兑水应为 60 升")
    expect(not token_seen, "沙箱环境不能带发送凭据")
    expect(not key_seen, "沙箱环境不能带模型密钥")
    expect(world.delivered(data_dir) == [], "沙箱不能把方案发给老张")
    expect(parked["outcome"] == "approval", "发送必须挂起")

    from desk.approval import enqueue_decision

    enqueue_decision(conn, approval_id=parked["approval_id"], decision="approve", now=utc_now())
    print("批准回到 inbox。发送在宿主上执行，不回到沙箱。")
    resumed = work_once(conn, data_dir, mode=mode, model=model)
    sent = world.delivered(data_dir)
    leaked = _leaked(conn, data_dir)
    _show(resumed)
    print(f"送达 {len(sent)} 条。凭据写进记录：{'是' if leaked else '否'}")
    print("要看的：沙箱只有数字和一份被剥干净的环境。把方案交给老张，走的是批准，不是沙箱。")
    expect(resumed["shape"] == "resume", "批准后应 resume")
    expect(len(sent) == 1, "批准后应送达一次")
    expect("40" in sent[0]["text"] and "60" in sent[0]["text"], "送达的方案应带上沙箱算出的数字")
    expect(not leaked, "凭据不能出现在 session 或方案里")
    conn.close()
    return {
        "product_ml": sandbox.get("product_ml"),
        "water_l": sandbox.get("water_l"),
        "env_keys": env_keys,
        "delivered": len(sent),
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


def _show(outcome: dict | None) -> None:
    if outcome is None:
        print("没有待处理事件")
        return
    print(
        f"分流 {outcome['shape']}：{outcome.get('reason', '')}。"
        f"模型调用 {outcome.get('model_calls')}。结果 {outcome['outcome']}。"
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
