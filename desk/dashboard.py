"""Local teaching page. It reads data/ and does not run the worker."""

from __future__ import annotations

import json
import threading
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from desk.observe import read_board
from desk.words import KIND, OUTCOME, PHASE, SHAPE, STATUS, TIMER_KIND, forecast_name, label, pointer_name

HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def serve(*, root: Path | None = None, port: int = DEFAULT_PORT) -> None:
    base = root or Path.cwd()
    server = open_server(base, port)
    actual = server.server_address[1]
    print(f"观察页 http://{HOST}:{actual}")
    print(f"数据目录 {base / 'data'}")
    print("另开终端：python3 -m desk demo all --stub")
    thread = server._desk_thread
    try:
        thread.join()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def open_server(root: Path, port: int = 0) -> ThreadingHTTPServer:
    handler = _handler(root.resolve())
    try:
        server = ThreadingHTTPServer((HOST, port), handler)
    except OSError as exc:
        raise SystemExit(f"端口 {port} 打不开：{exc}") from exc
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    server._desk_thread = thread
    return server


def _handler(root: Path):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/api/state":
                body = json.dumps(read_board(root), ensure_ascii=False).encode("utf-8")
                self._send(200, "application/json; charset=utf-8", body)
                return
            if path in ("/", "/view"):
                board = render_board(read_board(root))
                if path == "/view":
                    self._send(200, "text/html; charset=utf-8", board.encode("utf-8"))
                    return
                page = render_page(board)
                self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
                return
            self._send(404, "text/plain; charset=utf-8", "没有这一页".encode("utf-8"))

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args) -> None:
            return

    return Handler


def render_page(board_html: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>老张的番茄地 · 控制面</title>
<style>
:root {{ color-scheme: light; }}
body {{ margin: 0; background: #f3efe4; color: #1d1a15; font: 16px/1.5 "Segoe UI", "PingFang SC", "Noto Sans CJK SC", "Noto Sans SC", sans-serif; }}
header.top {{ position: sticky; top: 0; background: #243024; color: #f3efe4; padding: 16px 22px 12px; }}
header.top h1 {{ margin: 0 0 4px; font-size: 22px; font-weight: 650; }}
header.top p {{ margin: 0; max-width: 46rem; }}
header.top code {{ color: #f3efe4; }}
main {{ padding: 18px 22px 48px; max-width: 920px; }}
section.scene {{ background: #fffdf8; border: 1px solid #ddd4c4; border-radius: 8px; padding: 16px 16px 8px; margin: 0 0 18px; scroll-margin-top: 148px; }}
h2 {{ margin: 0 0 8px; font-size: 20px; }}
h3 {{ margin: 16px 0 6px; font-size: 15px; letter-spacing: 0.02em; }}
.legend {{ margin: 8px 0 0; font-size: 14px; color: #d9d3c5; }}
.world, .columns {{ display: grid; gap: 8px 16px; }}
.world {{ grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); margin: 8px 0; }}
.world div, .card {{ background: #f7f3ea; border-radius: 6px; padding: 8px 10px; overflow-wrap: anywhere; }}
.k {{ display: block; color: #6d655b; font-size: 12px; }}
article {{ border-left: 4px solid #c8bfb0; padding: 8px 10px; margin: 8px 0; background: #fff; }}
article.wake[data-shape="skip"] {{ border-color: #5c6b73; }}
article.wake[data-shape="rule_remind"] {{ border-color: #2f5d50; }}
article.wake[data-shape="replay"] {{ border-color: #6b542f; }}
article.wake[data-shape="react"] {{ border-color: #8a3d2f; }}
article.wake[data-shape="resume"] {{ border-color: #3d4f8a; }}
.shape {{ font-weight: 650; margin-right: 8px; }}
.calls {{ font-variant-numeric: tabular-nums; }}
.calls[data-model-calls="0"] {{ background: #e5f0df; padding: 1px 6px; border-radius: 4px; }}
.muted {{ color: #6d655b; font-size: 13px; }}
ul {{ margin: 6px 0; padding-left: 1.2rem; }}
table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
th, td {{ text-align: left; vertical-align: top; padding: 4px 6px; border-bottom: 1px solid #ece4d6; }}
.empty {{ color: #6d655b; }}
@media (max-width: 640px) {{
  header.top, main {{ padding-left: 12px; padding-right: 12px; }}
}}
</style>
</head>
<body>
<header class="top">
  <h1>老张东边这块番茄地</h1>
  <p>控制面观察页。它只读 <code>data/</code>，不跑 worker，也不叫模型。大约每秒刷新。</p>
  <p class="legend">先看这一轮要不要推理。不必再处理、按规则提醒、按上次结果重做，这三种都不叫模型。兑药用的是控制面里写好的公式。模型当场写的脚本放进临时容器，容器没有网络，跑完就关掉。今天的雨由控制面记进档案。话和打药方案都由控制面交给老张。</p>
</header>
<main>
{board_html}
</main>
<script>
function reveal() {{
  if (!location.hash) return;
  const el = document.querySelector(location.hash);
  if (el) el.scrollIntoView();
}}
reveal();
async function refresh() {{
  try {{
    const html = await (await fetch("/view", {{cache: "no-store"}})).text();
    const holder = document.createElement("div");
    holder.innerHTML = html;
    const next = holder.querySelector("#board");
    const cur = document.querySelector("#board");
    if (next && cur && cur.innerHTML !== next.innerHTML) {{
      const y = window.scrollY;
      cur.replaceWith(next);
      window.scrollTo(0, y);
    }}
  }} catch (err) {{}}
  setTimeout(refresh, 1000);
}}
setTimeout(refresh, 1000);
</script>
</body>
</html>
"""


def render_board(state: dict) -> str:
    scenes = state.get("scenes") or []
    if not scenes:
        body = '<p class="empty">还没有场次。在仓库根目录另开终端跑 <code>python3 -m desk demo all --stub</code>。</p>'
    else:
        body = "".join(_scene(scene) for scene in scenes)
    return f'<div id="board">{body}</div>'


def _scene(scene: dict) -> str:
    letter = escape(str(scene.get("letter") or ""))
    title = escape(str(scene.get("title") or ""))
    name = escape(str(scene.get("name") or ""))
    parts = [
        f'<section class="scene" id="scene-{name}">',
        f"<h2>{letter} {title}</h2>",
        f'<p class="muted">data/{name}</p>',
    ]
    if scene.get("error"):
        parts.append(f'<p class="empty">正在写库，下一秒再看：{escape(str(scene["error"]))}</p>')
    parts.append("<h3>这块地</h3>")
    parts.append(_world(scene.get("world")))
    parts.append(_archive_table(scene.get("archive") or []))
    parts.append(_memory(scene))
    parts.append("<h3>时间线</h3>")
    parts.append(_trace(scene.get("trace") or [], scene.get("inbox") or []))
    parts.append("<h3>定时提醒</h3>")
    parts.append(_timers(scene.get("timers") or []))
    parts.append("<h3>待办</h3>")
    parts.append(_inbox(scene.get("inbox") or []))
    parts.append("<h3>要发给老张的话</h3>")
    parts.append(_outbox(scene))
    parts.append("</section>")
    return "".join(parts)


def _world(plot: dict | None) -> str:
    if not plot:
        return '<p class="empty">还没有地块。</p>'
    weather = plot.get("weather") or {}
    spray = plot.get("spray") or {}
    frost = "有" if weather.get("frost_risk") else "无"
    rain = "有" if weather.get("rain") else "无"
    applied = "已打" if spray.get("applied") else "未打"
    cells = [
        ("农民", plot.get("farmer")),
        ("地块", plot.get("plot")),
        ("作物", plot.get("crop")),
        ("面积", f"{plot.get('area_mu')} 亩"),
        ("生育期", plot.get("stage")),
        ("土壤", plot.get("soil")),
        ("预报", forecast_name(weather.get("forecast_id"))),
        ("最低温", f"{weather.get('low_c')} °C"),
        ("霜", frost),
        ("雨", rain),
        ("药", spray.get("product")),
        ("稀释", f"{spray.get('dilution')} 倍"),
        ("每亩水", f"{spray.get('water_l_per_mu')} 升"),
        ("用药状态", applied),
        ("安全间隔到", spray.get("safe_after")),
    ]
    rendered = []
    for label, value in cells:
        rendered.append(f"<div><span class=\"k\">{escape(label)}</span>{escape(_text(value))}</div>")
    return f'<div class="world">{"".join(rendered)}</div>'


def _archive_table(rows: list[dict]) -> str:
    if not rows:
        return ""
    body = []
    for row in rows:
        body.append(
            "<tr>"
            f"<td>{escape(str(row.get('date') or ''))}</td>"
            f"<td>{escape(str(row.get('low_c') if row.get('low_c') is not None else ''))}</td>"
            f"<td>{escape(str(row.get('rain_mm') if row.get('rain_mm') is not None else ''))}</td>"
            f"<td>{'有' if row.get('frost') else '无'}</td>"
            "</tr>"
        )
    return (
        "<h3>天气档案</h3>"
        '<p class="muted">这份档案放在控制面里。到点之后，控制面把今天的天气补上一行。临时容器只能读一份副本。</p>'
        "<table><thead><tr><th>日期</th><th>最低温</th><th>雨量毫米</th><th>霜</th></tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table>"
    )


def _memory(scene: dict) -> str:
    told = scene.get("told") or []
    progress = scene.get("progress") or {}
    waiting = None if not progress else progress.get("waiting_approval")
    told_text = "、".join(pointer_name(item) for item in told) if told else "还没有"
    waiting_text = waiting or "（无）"
    return (
        f'<p class="muted">已经告诉过：{escape(told_text)}。还在等的批准：{escape(str(waiting_text))}。</p>'
    )


def _trace(events: list[dict], inbox: list[dict] | None = None) -> str:
    if not events:
        return '<p class="empty">这一场还没有醒来。</p>'
    inbox = inbox or []
    chunks = []
    for index, event in enumerate(events, start=1):
        if event.get("kind") == "tick":
            chunks.append(_tick(index, event))
        elif event.get("kind") == "archive":
            chunks.append(_archive_event(index, event))
        else:
            chunks.append(_wake(index, event, {row.get("id"): row for row in inbox}))
    return "".join(chunks)


def _wake(index: int, event: dict, inbox_by_id: dict | None = None) -> str:
    shape = str(event.get("shape") or "")
    outcome = str(event.get("outcome") or "")
    calls = int(event.get("model_calls") or 0)
    delivered = int(event.get("delivered_count") or 0)
    sandbox = event.get("sandbox") or None
    env = ""
    if sandbox:
        env = ",".join(str(key) for key in sandbox.get("env_keys") or [])
    attrs = " ".join(
        [
            'class="wake"',
            f'data-shape="{escape(shape, quote=True)}"',
            f'data-outcome="{escape(outcome, quote=True)}"',
            f'data-model-calls="{calls}"',
            f'data-delivered="{delivered}"',
        ]
    )
    if env:
        attrs += f' data-env="{escape(env, quote=True)}"'
    if sandbox:
        attrs += f' data-runner="{escape(str(sandbox.get("runner") or ""), quote=True)}"'
        attrs += f' data-network="{escape(str(sandbox.get("network") or ""), quote=True)}"'
    shape_label = label(SHAPE, shape)
    outcome_label = label(OUTCOME, outcome)
    dealt = _dealt(event, inbox_by_id or {})
    sent = "打药方案还没有送出。" if delivered == 0 else f"打药方案已经送出 {delivered} 条。"
    lines = [
        f"<article {attrs}>",
        f'<p><span class="muted">第 {index} 步</span> '
        f'<span class="shape">{escape(shape_label)}</span>'
        f'<span class="calls" data-model-calls="{calls}">叫了模型 {calls} 次</span></p>',
        f"<p>结果：{escape(outcome_label)}。{escape(sent)}</p>",
    ]
    if dealt:
        lines.append(f"<p>这一轮处理的是：{escape(dealt)}</p>")
    if event.get("reason"):
        lines.append(f'<p class="muted">{escape(str(event["reason"]))}</p>')
    if event.get("detail") and event.get("detail") != event.get("reason"):
        lines.append(f"<p>{escape(str(event['detail']))}</p>")
    for tool in event.get("host_tools") or []:
        lines.append(_host_tool(tool))
    if sandbox:
        lines.append(_sandbox(sandbox))
    if event.get("approval_id"):
        lines.append(f'<p>批准号 {escape(str(event["approval_id"]))}</p>')
    lines.append("</article>")
    return "".join(lines)


def _dealt(event: dict, inbox_by_id: dict) -> str:
    bodies = []
    for event_id in event.get("event_ids") or []:
        row = inbox_by_id.get(event_id)
        if row and row.get("body"):
            bodies.append(str(row["body"]))
    return "；".join(bodies)


def _host_tool(tool: dict) -> str:
    return (
        f'<p data-where="host" data-tool="{escape(str(tool.get("name") or ""), quote=True)}">'
        "控制面里写好的兑药公式："
        f"用药 {escape(_text(tool.get('product_ml')))} 毫升，"
        f"兑水 {escape(_text(tool.get('water_l')))} 升"
        f"（{escape(_text(tool.get('area_mu')))} 亩，稀释 {escape(_text(tool.get('dilution')))} 倍）。"
        "这段公式可以事先看过，不放进临时容器。</p>"
    )


def _sandbox(sandbox: dict) -> str:
    keys = [str(key) for key in sandbox.get("env_keys") or []]
    key_text = "、".join(keys) if keys else "（空）"
    cred = "临时容器里出现了不该有的凭据。" if sandbox.get("credentials_present") else "临时容器里没有发送凭据，也没有模型密钥。"
    if sandbox.get("runner") == "stub":
        ran = "这次没有启动真正的容器，只用同一段脚本、同一份只读档案在旁边算完。"
    else:
        ran = "这次是在临时容器里算的。"
    return (
        "<p>模型当场写了一段脚本，用来数档案里的雨。"
        f"{escape(ran)}"
        "临时容器没有网络，只能读档案的副本，跑完就关掉。"
        f"算出下雨 {escape(_text(sandbox.get('rainy_days')))} 天，累计 {escape(_text(sandbox.get('rain_mm')))} 毫米。"
        f"它看见的环境只有：{escape(key_text)}。{escape(cred)}"
        "把这句话告诉老张的是控制面，不是容器。</p>"
    )


def _archive_event(index: int, event: dict) -> str:
    appended = "true" if event.get("appended") else "false"
    verb = "追加" if event.get("appended") else "已有，不重复写"
    return (
        f'<article class="archive" data-kind="archive" data-where="host" data-appended="{appended}">'
        f'<p><span class="muted">第 {index} 步</span> '
        f'<span class="shape">天气档案</span></p>'
        f"<p>控制面{verb} {escape(str(event.get('date') or ''))} 的天气。临时容器不负责记住昨天。</p>"
        "</article>"
    )


def _tick(index: int, event: dict) -> str:
    checked = event.get("checked") or []
    if not checked:
        body = '<p data-due="false" data-fired="false">没有定时器。</p>'
    else:
        rows = []
        for item in checked:
            due = "true" if item.get("due") else "false"
            fired = "true" if item.get("fired") else "false"
            rows.append(
                f'<p data-due="{due}" data-fired="{fired}">'
                f'{escape(_tick_label(item))} · {escape(str(item.get("note") or ""))}'
                f'</p>'
            )
        body = "".join(rows)
    return (
        f'<article class="tick" data-kind="tick">'
        f'<p><span class="muted">第 {index} 步</span> <span class="shape">看一次定时提醒</span></p>'
        f"{body}</article>"
    )


def _tick_label(item: dict) -> str:
    if item.get("archived"):
        return "到点了。控制面把今天的天气记进档案，不另开一条待办"
    if item.get("fired"):
        return "到点了。写成一条待办"
    if item.get("status") == "done":
        return "这次已经结束"
    if item.get("due"):
        return "已经到点，还没有写成待办"
    return "还没到点，先不动"


def _timers(timers: list[dict]) -> str:
    if not timers:
        return '<p class="empty">没有定时器。</p>'
    rows = []
    for timer in timers:
        phase = label(PHASE, timer.get("phase"))
        rows.append(
            "<tr>"
            f"<td>{escape(phase)}</td>"
            f"<td>{escape(label(TIMER_KIND, timer.get('kind')))}</td>"
            f"<td>{escape(str(timer.get('due_at') or ''))}</td>"
            f"<td>{escape(str(timer.get('note') or ''))}</td>"
            "</tr>"
        )
    return (
        "<table><thead><tr><th>现在</th><th>哪一种</th><th>到期时间</th><th>要看的事</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _inbox(rows: list[dict]) -> str:
    if not rows:
        return '<p class="empty">待办是空的。</p>'
    user_times = [row.get("created_at") for row in rows if row.get("kind") == "user_message" and row.get("created_at")]
    first_user = min(user_times) if user_times else None
    body = []
    for row in rows:
        note = ""
        if (
            row.get("kind") == "user_message"
            and first_user
            and row.get("created_at")
            and row["created_at"] > first_user
        ):
            note = "前一批已经领走之后才到，所以没有并进上一轮。"
        text = escape(str(row.get("body") or ""))
        if note:
            text += f'<br><span class="muted">{escape(note)}</span>'
        body.append(
            "<tr>"
            f"<td>{escape(label(STATUS, row.get('status')))}</td>"
            f"<td>{escape(label(KIND, row.get('kind')))}</td>"
            f"<td>{text}</td>"
            "</tr>"
        )
    return (
        "<table><thead><tr><th>状态</th><th>是什么</th><th>内容</th></tr></thead>"
        f"<tbody>{''.join(body)}</tbody></table>"
    )


def _outbox(scene: dict) -> str:
    rows = scene.get("outbox") or []
    delivered = scene.get("delivered") or []
    sessions = scene.get("sessions") or []
    pending = [item for item in sessions if item.get("status") == "awaiting_approval"]
    chunks = []
    if pending:
        chunks.append("<p>还在等老张点头，打药方案还没有发出去。</p>")
        for item in pending:
            pending_body = item.get("pending") or {}
            chunks.append(f"<p>{escape(str(pending_body.get('summary') or item.get('id')))}</p>")
    elif not any(row.get("kind") == "message" for row in rows) and not delivered:
        chunks.append("<p>保持沉默。给老张的消息是 0 条。</p>")
    messages = [row for row in rows if row.get("kind") == "message"]
    approvals = [row for row in rows if row.get("kind") == "approval"]
    if messages:
        chunks.append(f"<p>发给老张 {len(messages)} 条。</p><ul>")
        for row in messages:
            chunks.append(f"<li>{escape(str(row.get('body') or ''))}</li>")
        chunks.append("</ul>")
    if approvals:
        chunks.append(f"<p>请求批准 {len(approvals)} 条。</p><ul>")
        for row in approvals:
            chunks.append(f"<li>{escape(str(row.get('body') or ''))}</li>")
        chunks.append("</ul>")
    chunks.append(f"<p>已经送出的打药方案 {len(delivered)} 条。</p>")
    if delivered:
        chunks.append("<ul>")
        for item in delivered:
            chunks.append(f"<li>{escape(str(item.get('text') or ''))}</li>")
        chunks.append("</ul>")
    return "".join(chunks)


def _text(value: object) -> str:
    if value is None:
        return "—"
    return str(value)
