"""Architecture figures for the article.

Boxes sit in space. The table is the object in the middle.
Numbered arrows, solid or dashed, are the path.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent
FONT_PATH = "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"
SCALE = 2

WHITE = (255, 255, 255)
INK = (32, 32, 32)
MUTED = (130, 130, 130)
HAIR = (226, 222, 214)
TABLE = (247, 245, 241)
ACCENT = (217, 78, 28)
QUIET = (150, 150, 150)
FRAME = (32, 32, 32)


class Canvas:
    def __init__(self, w: int, h: int):
        self.w = w
        self.h = h
        self.im = Image.new("RGB", (w * SCALE, h * SCALE), WHITE)
        self.d = ImageDraw.Draw(self.im)
        self._fonts: dict[int, ImageFont.FreeTypeFont] = {}

    def font(self, size: int) -> ImageFont.FreeTypeFont:
        if size not in self._fonts:
            self._fonts[size] = ImageFont.truetype(FONT_PATH, size * SCALE)
        return self._fonts[size]

    def s(self, n: float) -> int:
        return int(round(n * SCALE))

    def text(self, xy, content, size, fill=INK):
        self.d.text((self.s(xy[0]), self.s(xy[1])), content, font=self.font(size), fill=fill)

    def width(self, content: str, size: int) -> int:
        return int(self.font(size).getlength(content) / SCALE)

    def wrap(self, content: str, size: int, max_w: int) -> list[str]:
        if max_w <= 0:
            return [content]
        lines: list[str] = []
        cur = ""
        for ch in content:
            trial = cur + ch
            if cur and self.width(trial, size) > max_w:
                lines.append(cur)
                cur = ch
            else:
                cur = trial
        if cur:
            lines.append(cur)
        return lines or [""]

    def rect(self, box, fill, outline=FRAME, radius=12, width=2):
        x0, y0, x1, y1 = box
        self.d.rounded_rectangle(
            (self.s(x0), self.s(y0), self.s(x1), self.s(y1)),
            radius=self.s(radius),
            fill=fill,
            outline=outline,
            width=max(1, self.s(width)),
        )

    def line(self, a, b, fill=ACCENT, width=2):
        self.d.line(
            (self.s(a[0]), self.s(a[1]), self.s(b[0]), self.s(b[1])),
            fill=fill,
            width=max(1, self.s(width)),
        )

    def save(self, name: str) -> None:
        path = OUT / name
        self.im.save(path, "PNG")
        print(path.name, self.im.size)


class Fig:
    def __init__(self, c: Canvas, ox: int = 0, oy: int = 0):
        self.c = c
        self.ox = ox
        self.oy = oy

    def p(self, x: float, y: float) -> tuple[float, float]:
        return (self.ox + x, self.oy + y)

    def box(self, x, y, w, h, title, subtitle, quiet=False) -> tuple[int, int, int, int]:
        x, y = self.p(x, y)
        stroke = QUIET if quiet else FRAME
        self.c.rect((x, y, x + w, y + h), WHITE, stroke, radius=12, width=2)
        title_fill = QUIET if quiet else INK
        self.c.text((x + 12, y + 10), title, 16, title_fill)
        sub = QUIET if quiet else MUTED
        ty = y + 32
        for line in self.c.wrap(subtitle, 12, w - 24):
            self.c.text((x + 12, ty), line, 12, sub)
            ty += 16
        return (x, y, x + w, y + h)

    def table(self, x, y, w, title, subtitle, columns, rows) -> tuple[int, int, int, int]:
        """columns: list of (name, width). rows: list of (cells, kind)."""
        x, y = self.p(x, y)
        pad = 14
        head = 26
        parsed = []
        for cells, kind in rows:
            wrapped = []
            row_h = 28
            for value, (_name, col_w) in zip(cells, columns):
                lines = self.c.wrap(str(value), 14, col_w - 12)
                wrapped.append(lines)
                row_h = max(row_h, 8 + len(lines) * 18)
            parsed.append((wrapped, kind, row_h))
        body = sum(item[2] for item in parsed) or 32
        height = 36 + head + body + 10
        self.c.rect((x, y, x + w, y + height), TABLE, HAIR, radius=14, width=1)
        self.c.text((x + pad, y + 10), title, 16, ACCENT)
        self.c.text((x + pad + self.c.width(title, 16) + 8, y + 14), subtitle, 12, MUTED)
        col_x = x + pad
        hy = y + 36
        for name, col_w in columns:
            self.c.text((col_x, hy), name, 12, MUTED)
            col_x += col_w
        ry = hy + head
        runs: list[tuple[int, int]] = []
        run_start = None
        for wrapped, kind, row_h in parsed:
            if kind == "hot":
                if run_start is None:
                    run_start = ry
            elif run_start is not None:
                runs.append((run_start, ry))
                run_start = None
            fill = MUTED if kind == "quiet" else INK
            cx = x + pad
            for lines, (_name, col_w) in zip(wrapped, columns):
                ty = ry + 4
                last = _name == columns[-1][0]
                color = ACCENT if kind == "hot" and last else fill
                for line in lines:
                    self.c.text((cx, ty), line, 14, color)
                    ty += 18
                cx += col_w
            ry += row_h
        if run_start is not None:
            runs.append((run_start, ry))
        for y0, y1 in runs:
            self.c.rect((x + 8, y0 - 2, x + w - 8, y1 + 2), None, ACCENT, radius=8, width=2)
        if not parsed:
            self.c.text((x + pad, ry + 4), "空的", 14, QUIET)
        return (x, y, x + w, y + height)

    def arrow(self, pts, label, dashed=False, side=1, color=ACCENT, label_at=None):
        pts = [self.p(x, y) for x, y in pts]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if dashed:
                self._dash(x0, y0, x1, y1, color)
            else:
                self.c.line((x0, y0), (x1, y1), color, 2)
        self._head(pts[-2], pts[-1], color)
        if label_at is not None:
            lx, ly = self.p(*label_at)
            self.c.text((lx, ly), label, 13, color)
            return
        seg = max(zip(pts, pts[1:]), key=lambda ab: abs(ab[1][0] - ab[0][0]) + abs(ab[1][1] - ab[0][1]))
        (x0, y0), (x1, y1) = seg
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy) or 1
        px, py = -dy / length, dx / length
        tw = self.c.width(label, 13)
        self.c.text((mx - tw / 2 + px * 12 * side, my - 8 + py * 14 * side), label, 13, color)

    def _dash(self, x0, y0, x1, y1, color):
        length = math.hypot(x1 - x0, y1 - y0)
        if length < 1:
            return
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        d = 0
        while d < length:
            d2 = min(d + 7, length)
            self.c.line((x0 + ux * d, y0 + uy * d), (x0 + ux * d2, y0 + uy * d2), color, 2)
            d += 12

    def _head(self, a, b, color):
        x0, y0 = a
        x1, y1 = b
        ang = math.atan2(y1 - y0, x1 - x0)
        size = 9
        left = ang + math.pi - 0.45
        right = ang + math.pi + 0.45
        p1 = (x1 + size * math.cos(left), y1 + size * math.sin(left))
        p2 = (x1 + size * math.cos(right), y1 + size * math.sin(right))
        self.c.d.polygon(
            [(self.c.s(x1), self.c.s(y1)), (self.c.s(p1[0]), self.c.s(p1[1])), (self.c.s(p2[0]), self.c.s(p2[1]))],
            fill=color,
        )

    def moment(self, text):
        self.c.text(self.p(8, 0), text, 15, INK)


def canvas_for(panels: list[tuple[str, int]]) -> tuple[Canvas, list[Fig]]:
    """panels: (moment label, body height). Returns canvas and a Fig per panel."""
    gap = 36
    height = 12
    slots = []
    for _label, body in panels:
        slots.append(height)
        height += 22 + body + gap
    height -= gap - 8
    c = Canvas(960, height)
    figs = []
    for (label, _body), top in zip(panels, slots):
        fig = Fig(c, 16, top)
        fig.moment(label)
        figs.append(Fig(c, 16, top + 24))
    return c, figs


COLS2 = [("内容", 430), ("状态", 120)]


def overview() -> None:
    c = Canvas(960, 620)
    f = Fig(c)
    f.box(400, 4, 160, 56, "老张", "说话或点头")
    f.table(
        230,
        96,
        500,
        "待办",
        "先记在这里",
        [("内容", 340), ("状态", 130)],
        [(["更早的事", "已完成"], "quiet"), (["刚记下的一句", "待处理"], "hot")],
    )
    f.box(380, 292, 200, 64, "控制面", "一次只醒一个")
    f.box(380, 420, 200, 64, "这一轮", "先分流，再决定")
    f.box(660, 412, 280, 78, "要发给老张的话", "没有新话，这里就是空的")
    f.box(8, 110, 170, 68, "定时提醒", "没到点不进待办")
    f.box(8, 500, 190, 64, "记忆", "只留已经说过的记号")
    f.box(230, 530, 220, 58, "天气档案", "一天天的雨记在这里")
    f.box(660, 530, 280, 64, "临时容器", "问这几天的雨才进去", quiet=True)

    f.arrow([(480, 60), (480, 96)], "1 记下", label_at=(492, 66))
    f.arrow([(400, 24), (186, 24), (186, 324), (380, 324)], "2 叫醒", dashed=True, label_at=(250, 4))
    f.arrow([(480, 230), (480, 292)], "3 领走", label_at=(488, 248))
    f.arrow([(580, 324), (800, 324), (800, 170), (730, 170)], "6 标成已完成", label_at=(610, 300))
    f.arrow([(480, 356), (480, 420)], "4 先分流", label_at=(488, 372))
    f.arrow([(580, 452), (660, 452)], "5 有话才写", label_at=(582, 428))
    f.arrow([(93, 178), (93, 208), (230, 208)], "到点才写入", label_at=(108, 214))
    f.arrow([(100, 500), (100, 356), (380, 356)], "看记号", dashed=True, label_at=(108, 420))
    f.arrow([(480, 484), (480, 556), (660, 556)], "问雨才进", dashed=True, color=QUIET, label_at=(496, 512))
    c.save("overview.png")


def scene_a() -> None:
    c, (top, bot) = canvas_for([("领走已经排好的三句", 430), ("后到的那一句，自己再走", 400)])
    a = top
    a.box(8, 70, 130, 64, "老张", "连说了三句")
    a.table(
        200,
        8,
        430,
        "待办",
        "领走时只取前三句",
        [("老张说的话", 290), ("状态", 110)],
        [
            (["叶子看着发黄", "处理中"], "hot"),
            (["要不要浇水", "处理中"], "hot"),
            (["剩下的那瓶药还能不能用", "处理中"], "hot"),
            (["明天早上能进地打药吗？", "待处理"], "quiet"),
        ],
    )
    a.box(680, 8, 250, 64, "控制面", "一次只醒一个")
    a.box(680, 110, 250, 64, "这一轮", "需要推理")
    a.table(
        680,
        210,
        250,
        "要发给老张的话",
        "只写一条",
        [("内容", 230)],
        [(["老张，就这块番茄地：叶子发黄先别加药，也先别用剩下的那瓶。土不干就先不浇，等安全间隔过了再看。"], "hot")],
    )
    a.arrow([(138, 102), (200, 102)], "1 写下", side=-1)
    a.arrow([(630, 40), (680, 40)], "3 领走", side=-1)
    a.arrow([(168, 40), (168, 8), (805, 8)], "2 叫醒", dashed=True, side=-1)
    a.arrow([(805, 72), (805, 110)], "4 需要推理", side=1)
    a.arrow([(805, 174), (805, 210)], "5 写成一条", side=1)

    b = bot
    b.table(
        8,
        8,
        480,
        "待办",
        "前三句已经做完",
        [("老张说的话", 340), ("状态", 110)],
        [
            (["先到的三句", "已完成"], "quiet"),
            (["明天早上能进地打药吗？", "处理中"], "hot"),
        ],
    )
    b.box(620, 8, 300, 64, "控制面", "再醒一次")
    b.box(620, 110, 300, 64, "这一轮", "需要推理")
    b.table(
        200,
        210,
        720,
        "要发给老张的话",
        "回答能不能进地",
        [("内容", 690)],
        [(["老张，明天早上先别进地打药。安全间隔还没过，叶子发黄也不要再加药。"], "hot")],
    )
    b.arrow([(488, 70), (620, 40)], "1 领走这一句", label_at=(500, 16))
    b.arrow([(770, 72), (770, 110)], "2 需要推理", label_at=(786, 78))
    b.arrow([(770, 174), (770, 210)], "3 写成另一条", label_at=(786, 180))
    c.save("a.png")


def scene_b() -> None:
    c = Canvas(960, 460)
    f = Fig(c, 16, 16)
    f.table(
        8,
        8,
        420,
        "定时提醒",
        "清晨看一次",
        [("要看的事", 250), ("现在", 140)],
        [
            (["清晨看天气和这块番茄地", "已经到点"], "hot"),
            (["下一次清晨检查", "还在等"], "plain"),
        ],
    )
    f.table(
        500,
        8,
        420,
        "待办",
        "到点才写进来",
        [("内容", 280), ("状态", 110)],
        [(["清晨看天气和这块番茄地", "已完成"], "hot")],
    )
    f.box(8, 230, 200, 70, "控制面", "被叫醒之后")
    f.box(280, 230, 200, 70, "这一轮", "需要推理")
    f.table(
        540,
        220,
        380,
        "要发给老张的话",
        "这一轮",
        [("内容", 360)],
        [],
    )
    f.arrow([(428, 60), (500, 60)], "1 写成待办", side=-1)
    f.arrow([(620, 130), (140, 230)], "2 叫醒", dashed=True, side=1)
    f.arrow([(208, 265), (280, 265)], "3 先分流", side=-1)
    f.arrow([(480, 265), (540, 250)], "4 决定不写", side=-1)
    c.save("b.png")


def scene_c() -> None:
    c, (top, bot) = canvas_for([("第一次到点", 360), ("同一场再到期", 340)])
    a = top
    a.box(8, 40, 180, 64, "定时提醒", "看夜里会不会降温")
    a.table(
        250,
        8,
        400,
        "待办",
        "到点写成一条",
        [("内容", 260), ("状态", 110)],
        [(["看夜里会不会降温", "已完成"], "hot")],
    )
    a.box(700, 8, 230, 64, "这一轮", "需要推理")
    a.table(
        250,
        160,
        680,
        "要发给老张的话",
        "只说一次",
        [("内容", 660)],
        [(["老张，今夜这块番茄地会降到 8°C。已经打上的药别再叠一遍，明天先别进地打第二遍。"], "hot")],
    )
    a.box(8, 200, 200, 70, "记忆", "今夜降温已经说过")
    a.arrow([(188, 72), (250, 50)], "1 写成待办", side=-1)
    a.arrow([(650, 50), (700, 40)], "2 需要推理", side=-1)
    a.arrow([(815, 72), (700, 160)], "3 说出降温", side=1)
    a.arrow([(250, 200), (140, 200)], "4 记下说过", side=-1)

    b = bot
    b.box(8, 30, 200, 70, "定时提醒", "周期性检查还在")
    b.table(
        270,
        8,
        420,
        "待办",
        "又到点了",
        [("内容", 280), ("状态", 110)],
        [(["看夜里会不会降温", "已完成"], "hot")],
    )
    b.box(780, 16, 150, 78, "这一轮", "不必再处理")
    b.box(8, 160, 220, 70, "记忆", "这场降温说过了")
    b.table(
        270,
        150,
        660,
        "要发给老张的话",
        "没有新的一句",
        [("内容", 640)],
        [(["上面那句还是仅有的一条", "已有"], "quiet")],
    )
    b.arrow([(208, 64), (270, 64)], "1 写成待办", label_at=(206, 40))
    b.arrow([(690, 50), (780, 50)], "2 不必再处理", label_at=(692, 28))
    b.arrow([(118, 160), (118, 200), (270, 200)], "3 看过记忆", dashed=True, label_at=(128, 168))
    c.save("c.png")


def scene_d() -> None:
    c, (top, bot) = canvas_for([("方案挂起，浇水在旁边先答", 420), ("点头写成新的待办，然后才发送", 380)])
    a = top
    a.box(8, 20, 160, 78, "老张", "要方案，又问浇水")
    a.table(
        220,
        8,
        420,
        "待办",
        "两件都先记下",
        [("老张说的话", 280), ("状态", 110)],
        [
            (["给这块番茄地出一个打药方案", "已完成"], "quiet"),
            (["今天下午能浇水吗", "已完成"], "hot"),
        ],
    )
    a.box(700, 8, 230, 96, "控制面", "2 亩，1500 倍，每亩 30 升。用药 40 毫升，兑水 60 升。")
    a.box(700, 140, 230, 58, "临时容器", "这一轮不进去", quiet=True)
    a.box(8, 200, 180, 64, "这一轮", "需要推理")
    a.table(
        220,
        190,
        710,
        "要发给老张的话",
        "方案还在等",
        [("内容", 540), ("状态", 140)],
        [
            (["打药方案：40 毫升、60 升。先别打，等你点头。", "等老张点头"], "hot"),
            (["今天下午先别浇。土还偏湿，药的安全间隔也没过。", "已写好"], "hot"),
        ],
    )
    a.arrow([(168, 58), (220, 58)], "1 记下", label_at=(172, 8))
    a.arrow([(640, 48), (700, 48)], "2 在这里算", label_at=(628, 0))
    a.arrow([(815, 104), (815, 140)], "不进", dashed=True, color=QUIET, label_at=(824, 112))
    a.arrow([(88, 98), (88, 200)], "3 需要推理", label_at=(96, 140))
    a.arrow([(188, 232), (220, 232)], "4 写两句", label_at=(20, 176))

    b = bot
    b.table(
        8,
        8,
        520,
        "待办",
        "点头是新的一条",
        [("内容", 360), ("状态", 120)],
        [
            (["方案还挂着", "等老张点头"], "quiet"),
            (["老张点头，可以发送", "处理中"], "hot"),
        ],
    )
    b.box(600, 8, 320, 64, "控制面", "先发送")
    b.box(600, 110, 320, 64, "这一轮", "接着上次挂起的事继续")
    b.table(
        160,
        210,
        760,
        "要发给老张的话",
        "发送之后补的一句",
        [("内容", 730)],
        [(["方案已经发给你了。凭据只在控制面发送时看一眼。"], "hot")],
    )
    b.arrow([(528, 70), (600, 40)], "1 领走点头", label_at=(536, 16))
    b.arrow([(760, 72), (760, 110)], "2 接着挂起的事", label_at=(772, 78))
    b.arrow([(760, 174), (760, 210)], "3 发送并补一句", label_at=(772, 180))
    c.save("d.png")


def scene_e() -> None:
    c, (top, bot) = canvas_for([("刚领走，还没开始想，就退出了", 340), ("话已经写下，还没标记完成", 380)])
    a = top
    a.box(8, 40, 160, 64, "老张", "今晚降温的事，提醒我一声")
    a.table(
        230,
        8,
        430,
        "待办",
        "退出时还停在这里",
        [("老张说的话", 290), ("状态", 110)],
        [(["今晚降温的事，提醒我一声", "处理中"], "hot")],
    )
    a.box(700, 20, 220, 70, "控制面", "领走后就退出了")
    a.table(
        230,
        170,
        690,
        "要发给老张的话",
        "这一刻还没有",
        [("内容", 670)],
        [],
    )
    a.arrow([(168, 72), (230, 50)], "1 记下", side=-1)
    a.arrow([(660, 50), (700, 50)], "2 领走", side=-1)
    a.arrow([(810, 90), (560, 170)], "3 停在这里", dashed=True, side=1)

    b = bot
    b.table(
        8,
        8,
        500,
        "待办",
        "还没标记完成",
        [("老张说的话", 340), ("状态", 120)],
        [(["明天先别打第二遍，这句送到就行", "处理中"], "hot")],
    )
    b.box(600, 8, 320, 64, "控制面", "重新领回同一条")
    b.box(600, 108, 320, 64, "这一轮", "按上次结果重做")
    b.table(
        160,
        200,
        760,
        "要发给老张的话",
        "退出前已经有这一句",
        [("内容", 740)],
        [(["老张，明天先别打第二遍。不会再写第二条。"], "hot")],
    )
    b.arrow([(508, 55), (600, 40)], "1 还在", label_at=(516, 18))
    b.arrow([(760, 72), (760, 108)], "2 按上次结果重做", label_at=(772, 78))
    b.arrow([(760, 172), (560, 200)], "3 不另写", label_at=(772, 176))
    c.save("e.png")


def scene_f() -> None:
    c, (top, bot) = canvas_for([("还没到 48 小时", 280), ("到点，以及再看一次", 400)])
    a = top
    a.box(8, 40, 220, 70, "定时提醒", "番茄地安全间隔，还没到点")
    a.table(
        340,
        20,
        400,
        "待办",
        "看了一次",
        [("内容", 280), ("状态", 90)],
        [],
    )
    a.box(780, 40, 150, 64, "控制面", "这一步不醒", quiet=True)
    a.arrow([(228, 75), (300, 75), (300, 50), (340, 50)], "不写", dashed=True, side=-1, color=QUIET)

    b = bot
    b.box(8, 30, 200, 70, "定时提醒", "安全间隔到了")
    b.table(
        270,
        8,
        420,
        "待办",
        "到点写成一条",
        [("内容", 280), ("状态", 110)],
        [(["番茄地安全间隔", "已完成"], "hot")],
    )
    b.box(800, 8, 140, 72, "这一轮", "按规则提醒")
    b.table(
        8,
        160,
        700,
        "要发给老张的话",
        "只此一条",
        [("内容", 680)],
        [(["老张，这块番茄地的安全间隔过了，可以进地。剩下的那瓶仍按原倍数，别加量。"], "hot")],
    )
    b.box(800, 200, 140, 86, "再看一次", "不必再处理", quiet=True)
    b.arrow([(208, 64), (270, 64)], "1 写入", label_at=(214, 42))
    b.arrow([(690, 44), (800, 44)], "2 按规则提醒", label_at=(694, 22))
    b.arrow([(800, 70), (640, 160)], "3 写成一句", label_at=(680, 96))
    b.arrow([(870, 80), (870, 200)], "4 再看", dashed=True, color=QUIET, label_at=(884, 120))
    c.save("f.png")


def scene_g() -> None:
    c = Canvas(960, 420)
    f = Fig(c, 16, 16)
    f.box(8, 24, 220, 78, "记忆", "今夜降温已经告诉过老张")
    f.box(8, 140, 220, 70, "定时提醒", "再看一眼今夜降温")
    f.table(
        290,
        16,
        420,
        "待办",
        "到点写成一条",
        [("内容", 280), ("状态", 110)],
        [(["再看一眼今夜降温", "已完成"], "hot")],
    )
    f.box(740, 16, 190, 78, "这一轮", "不必再处理")
    f.table(
        290,
        190,
        640,
        "要发给老张的话",
        "0 条",
        [("内容", 620)],
        [],
    )
    f.arrow([(228, 60), (290, 50)], "1 看见说过", dashed=True, side=-1)
    f.arrow([(118, 140), (118, 110), (360, 110)], "2 到点写入", side=1)
    f.arrow([(710, 55), (740, 55)], "3 不必再处理", side=-1)
    f.arrow([(835, 94), (600, 190)], "4 不写新话", side=1)
    c.save("g.png")


def scene_h() -> None:
    c, (top, bot) = canvas_for([("到点：补档案，不另开待办", 400), ("老张问这几天的雨", 420)])
    a = top
    a.box(8, 80, 180, 70, "定时提醒", "记下今天的雨，到点了")
    a.table(
        250,
        8,
        680,
        "天气档案",
        "控制面补上一行",
        [("日期", 90), ("最低温", 90), ("雨", 110), ("谁写下的", 340)],
        [
            (["12-01", "14°C", "0 毫米", "原来就在"], "quiet"),
            (["12-02", "9°C", "6 毫米", "原来就在"], "quiet"),
            (["12-03", "7°C", "18 毫米", "原来就在"], "quiet"),
            (["12-04", "11°C", "4 毫米", "原来就在"], "quiet"),
            (["12-06", "8°C", "12 毫米", "这一次由控制面补上"], "hot"),
        ],
    )
    a.table(
        250,
        250,
        400,
        "待办",
        "不另开",
        [("内容", 280), ("状态", 90)],
        [],
    )
    a.box(700, 270, 220, 64, "控制面", "这一步不叫模型", quiet=True)
    a.arrow([(188, 110), (250, 70)], "1 补上今天", label_at=(16, 156))
    a.arrow([(100, 150), (100, 290), (250, 290)], "2 不写待办", dashed=True, color=QUIET, label_at=(108, 200))

    b = bot
    b.box(8, 36, 160, 78, "老张", "看看这几天的雨，这块地还要不要进")
    b.table(
        220,
        8,
        400,
        "待办",
        "这一问先记下",
        [("老张说的话", 270), ("状态", 100)],
        [(["看看这几天的雨，这块地还要不要进。", "已完成"], "hot")],
    )
    b.box(740, 8, 190, 64, "这一轮", "需要推理")
    b.box(740, 108, 190, 80, "临时容器", "只读档案，没有网络，跑完就关")
    b.table(
        220,
        180,
        700,
        "要发给老张的话",
        "控制面来写",
        [("内容", 680)],
        [(["老张，档案里 5 天，下雨 4 天，累计 40.0 毫米。今天也有雨，先别进地。"], "hot")],
    )
    b.arrow([(168, 70), (220, 55)], "1 记下", label_at=(172, 36))
    b.arrow([(620, 48), (740, 40)], "2 需要推理", label_at=(624, 8))
    b.arrow([(835, 72), (835, 108)], "3 进容器算", label_at=(848, 78))
    b.arrow([(740, 160), (520, 180)], "4 话由控制面写", label_at=(600, 148))
    c.save("h.png")


def main() -> None:
    overview()
    scene_a()
    scene_b()
    scene_c()
    scene_d()
    scene_e()
    scene_f()
    scene_g()
    scene_h()


if __name__ == "__main__":
    main()
