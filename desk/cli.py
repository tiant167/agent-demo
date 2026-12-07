"""CLI: inject events, tick timers, run one worker, play a scenario."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from desk.approval import enqueue_decision
from desk.inbox import USER_MESSAGE, counts, enqueue
from desk.outbox import by_kind
from desk.scenarios import SCENARIOS, DemoFailure
from desk.store import plus, prepare, utc_now
from desk.timer import arm_followup, arm_schedule, list_timers, tick
from desk.worker import SimulatedCrash, WorkerBusy, work_once, work_until_idle
from desk.words import OUTCOME, SHAPE, STATUS, TIMER_KIND, label


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="desk", description="老张这块番茄地的控制面")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="创建本地数据目录")

    enqueue_parser = sub.add_parser("enqueue", help="写一条待办，不叫模型")
    enqueue_parser.add_argument("text")
    enqueue_parser.add_argument("--kind", default=USER_MESSAGE)

    follow = sub.add_parser("followup", help="登记一次 follow-up，不跑模型")
    follow.add_argument("--in", dest="delay", type=int, required=True, help="秒")
    follow.add_argument("--note", required=True)

    schedule = sub.add_parser("schedule", help="登记一个 schedule，不跑模型")
    schedule.add_argument("--every", type=int, required=True, help="间隔秒数")
    schedule.add_argument("--in", dest="delay", type=int, default=0, help="首次到期秒数")
    schedule.add_argument("--note", required=True)

    sub.add_parser("tick", help="把到点的提醒写成待办，不叫模型")

    work = sub.add_parser("work", help="醒来处理一轮待办")
    work.add_argument("--once", action="store_true")
    work.add_argument("--lease-seconds", type=int, default=30)
    work.add_argument("--crash-after", choices=("after_lease", "after_effect"))
    _add_mode(work)

    approve = sub.add_parser("approve", help="把点头写成一条待办，不直接发送")
    approve.add_argument("approval_id")
    deny = sub.add_parser("deny", help="把拒绝写成一条待办")
    deny.add_argument("approval_id")

    sub.add_parser("status", help="看待办、定时提醒、要发给老张的话")

    demo = sub.add_parser("demo", help="跑一个讲故事用的场景")
    demo.add_argument("name", choices=[*SCENARIOS, "all"])
    _add_mode(demo)

    dashboard = sub.add_parser("dashboard", help="打开老张的控制面板")
    dashboard.add_argument("--port", type=int, default=8765)
    dashboard.add_argument("--stub", action="store_true", help="即使写了密钥，也用本地固定回答")

    args = parser.parse_args(argv)
    if args.command == "dashboard":
        from desk.dashboard import serve

        serve(port=args.port, stub=args.stub)
        return 0
    try:
        return _dispatch(args)
    except DemoFailure as exc:
        print(f"未通过：{exc}", file=sys.stderr)
        return 1
    except WorkerBusy as exc:
        print(exc, file=sys.stderr)
        return 1
    except SimulatedCrash:
        return 75
    except KeyError as exc:
        print(f"没有这项待批准：{exc.args[0]}", file=sys.stderr)
        return 1


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "demo":
        return _demo(args)
    data_dir = _data_dir()
    conn = prepare(data_dir)
    try:
        if args.command == "init":
            print(f"数据目录 {data_dir}")
            return 0
        if args.command == "enqueue":
            event_id, created = enqueue(
                conn, kind=args.kind, body=args.text, now=utc_now()
            )
            print(f"{'写入' if created else '已存在'} {event_id} kind={args.kind}")
            return 0
        if args.command == "followup":
            due = plus(utc_now(), args.delay)
            timer_id = arm_followup(conn, note=args.note, due_at=due)
            print(f"{timer_id} follow-up 到期 {due}")
            return 0
        if args.command == "schedule":
            due = plus(utc_now(), args.delay)
            timer_id = arm_schedule(
                conn, note=args.note, due_at=due, every_seconds=args.every
            )
            print(f"{timer_id} schedule 首次 {due}，之后每 {args.every} 秒")
            return 0
        if args.command == "tick":
            fired = tick(conn, now=utc_now())
            if not fired:
                print("没有到点的提醒")
                return 0
            for item in fired:
                if item.get("archived") and not item.get("created"):
                    print(f"到点了，已把天气记进档案 {item['timer_id']}")
                elif item.get("event_id"):
                    print(f"到点了，写成待办 {item['event_id']}（{label(TIMER_KIND, item['kind'])}）")
                else:
                    print(f"到点了 {item['timer_id']}")
            return 0
        if args.command == "work":
            mode = resolve_mode(args)
            print("回答方式：本地固定回答" if mode == "stub" else "回答方式：真实接口")
            if args.once:
                outcome = work_once(
                    conn,
                    data_dir,
                    mode=mode,
                    lease_seconds=args.lease_seconds,
                    crash_after=args.crash_after,
                )
                print(_format_outcome(outcome))
                return 0
            outcomes = work_until_idle(conn, data_dir, mode=mode)
            if not outcomes:
                print(_format_outcome(None))
                return 0
            for outcome in outcomes:
                print(_format_outcome(outcome))
            return 0
        if args.command in ("approve", "deny"):
            decision = "approve" if args.command == "approve" else "deny"
            event_id = enqueue_decision(
                conn,
                approval_id=args.approval_id,
                decision=decision,
                now=utc_now(),
            )
            print(f"已写成待办 {event_id}。下一步：python3 -m desk work --once")
            return 0
        if args.command == "status":
            _print_status(conn, data_dir)
            return 0
    finally:
        conn.close()
    raise AssertionError(args.command)


def _demo(args: argparse.Namespace) -> int:
    mode = resolve_mode(args)
    names = list(SCENARIOS) if args.name == "all" else [args.name]
    failed = False
    for name in names:
        data_dir = Path("data") / name
        try:
            SCENARIOS[name](data_dir, mode=mode)
            print(f"[{name}] 通过")
        except DemoFailure as exc:
            print(f"[{name}] 未通过：{exc}")
            failed = True
    return 1 if failed else 0


def _print_status(conn, data_dir: Path) -> None:
    found = counts(conn)
    print(f"数据目录 {data_dir}")
    print(
        f"待办  待处理={found['pending']} 处理中={found['leased']} 已完成={found['done']}"
    )
    timers = list_timers(conn)
    print("定时提醒" if timers else "定时提醒  （没有）")
    for row in timers:
        print(
            f"  {label(TIMER_KIND, row['kind'])} {label(STATUS, row['status'])} "
            f"到期 {row['due_at']} {row['note']}"
        )
    for kind, caption in (("message", "要发给老张的话"), ("approval", "等老张点头的方案")):
        rows = by_kind(conn, kind)
        print(f"{caption} {len(rows)} 条")
        for row in rows:
            print(f"  {row['body']}")
    sessions = conn.execute("SELECT id, status FROM sessions ORDER BY id").fetchall()
    print("进行中的事" if sessions else "进行中的事  （没有）")
    for row in sessions:
        print(f"  {label(STATUS, row['status'])}")
    progress = data_dir / "memory" / "progress.json"
    if progress.exists():
        print(progress.read_text(encoding="utf-8").rstrip())


def _format_outcome(outcome: dict | None) -> str:
    if outcome is None:
        return "没有待处理的事，继续睡"
    extra = ""
    if outcome.get("approval_id"):
        extra = f" 编号 {outcome['approval_id']}。"
    return (
        f"怎么处理：{label(SHAPE, outcome.get('shape'))}。"
        f"叫了模型 {outcome.get('model_calls')} 次。"
        f"结果：{label(OUTCOME, outcome.get('outcome'))}。"
        f"{extra}{outcome['detail']}"
    )


def _add_mode(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--stub", action="store_true", help="强制使用本地 stub，不调用接口")
    parser.add_argument("--live", action="store_true", help="调用 OPENAI_* 配置的接口")


def resolve_mode(args: argparse.Namespace) -> str:
    if args.stub and args.live:
        raise SystemExit("不要同时指定 --stub 和 --live")
    if args.stub:
        return "stub"
    if args.live:
        if not os.environ.get("OPENAI_API_KEY", "").strip():
            raise SystemExit("没有 OPENAI_API_KEY，不能 --live")
        return "live"
    if os.environ.get("OPENAI_API_KEY", "").strip():
        return "live"
    return "stub"


def _data_dir() -> Path:
    return Path(os.environ.get("DESK_DATA_DIR", "data")).resolve()


def load_dotenv() -> None:
    candidates = [Path.cwd() / ".env", Path(__file__).resolve().parents[1] / ".env"]
    seen: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved in seen or not path.exists():
            continue
        seen.add(resolved)
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


if __name__ == "__main__":
    raise SystemExit(main())
