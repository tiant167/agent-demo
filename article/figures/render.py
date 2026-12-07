"""Draw the article figures. Logical pixels, saved at 2x so GitHub can show them sharp."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent
FONT_PATH = "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"
SCALE = 2

PAPER = (251, 247, 241)
CARD = (255, 253, 248)
INK = (36, 28, 22)
MUTED = (122, 114, 104)
LINE = (214, 204, 188)
QUIET_BG = (236, 231, 222)
QUIET_INK = (132, 124, 114)
HOT = (148, 52, 42)
HOT_BG = (255, 236, 230)
GREEN = (27, 92, 66)
GREEN_BG = (228, 240, 232)
BROWN = (122, 78, 40)
BROWN_BG = (246, 236, 220)


class Canvas:
    def __init__(self, w: int, h: int):
        self.w = w
        self.h = h
        self.im = Image.new("RGB", (w * SCALE, h * SCALE), PAPER)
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
        lines: list[str] = []
        cur = ""
        for ch in content:
            trial = cur + ch
            if self.width(trial, size) <= max_w:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = ch
        if cur:
            lines.append(cur)
        return lines or [""]

    def rect(self, box, fill, outline=LINE, radius=10, width=1):
        x0, y0, x1, y1 = box
        self.d.rounded_rectangle(
            (self.s(x0), self.s(y0), self.s(x1), self.s(y1)),
            radius=self.s(radius),
            fill=fill,
            outline=outline,
            width=max(1, self.s(width)),
        )

    def line(self, a, b, fill=HOT, width=2):
        self.d.line(
            (self.s(a[0]), self.s(a[1]), self.s(b[0]), self.s(b[1])),
            fill=fill,
            width=self.s(width),
        )

    def save(self, name: str) -> None:
        path = OUT / name
        self.im.save(path, "PNG")
        print(path.name, self.im.size)


def tone_colors(tone: str):
    if tone == "hot":
        return HOT_BG, HOT, HOT
    if tone == "green":
        return GREEN_BG, GREEN, GREEN
    if tone == "brown":
        return BROWN_BG, BROWN, BROWN
    if tone == "quiet":
        return QUIET_BG, LINE, QUIET_INK
    return CARD, LINE, INK


def title(c: Canvas, text: str, y: int = 18) -> int:
    c.text((24, y), text, 22, INK)
    return y + 36


def kicker(c: Canvas, x: int, y: int, text: str, fill=HOT) -> int:
    c.text((x, y), text, 15, fill)
    return y + 24


def steps(c: Canvas, x: int, y: int, items: list[tuple[str, str, str]], gap: int = 18) -> int:
    cursor = x
    height = 32
    for number, label, tone in items:
        _bg, border, fg = tone_colors(tone)
        tw = c.width(label, 14)
        width = 28 + 8 + tw + 12
        c.rect((cursor, y, cursor + width, y + height), _bg, border, radius=16, width=1)
        c.rect((cursor + 4, y + 4, cursor + 26, y + 28), border, border, radius=12)
        nw = c.width(number, 13)
        c.text((cursor + 4 + (22 - nw) / 2, y + 6), number, 13, CARD if tone != "quiet" else QUIET_INK)
        c.text((cursor + 32, y + 7), label, 14, fg)
        cursor += width + gap
    return y + height + 14


def table(c: Canvas, x: int, y: int, w: int, heading: str, columns: list[tuple[str, int]], rows: list[tuple[list[str], str]]) -> int:
    pad = 12
    head_h = 28
    c.text((x, y), heading, 15, GREEN)
    y += 22
    top = y
    # measure rows
    parsed = []
    for cells, tone in rows:
        lines = []
        row_h = 16
        for (value, col_w) in zip(cells, [col for _, col in columns]):
            wrapped = c.wrap(value, 15, col_w - 16)
            lines.append(wrapped)
            row_h = max(row_h, 10 + len(wrapped) * 20)
        parsed.append((lines, tone, row_h))
    body_h = sum(item[2] for item in parsed)
    total_h = head_h + body_h + 2
    c.rect((x, top, x + w, top + total_h), CARD, LINE, radius=12)
    # header bar
    c.rect((x, top, x + w, top + head_h), (245, 240, 232), LINE, radius=12)
    c.d.rectangle((c.s(x), c.s(top + 14), c.s(x + w), c.s(top + head_h)), fill=(245, 240, 232))
    col_x = x + pad
    for name, col_w in columns:
        c.text((col_x, top + 5), name, 13, MUTED)
        col_x += col_w
    y = top + head_h
    for lines, tone, row_h in parsed:
        bg, _border, fg = tone_colors(tone)
        c.d.rectangle((c.s(x + 1), c.s(y), c.s(x + w - 1), c.s(y + row_h)), fill=bg)
        if tone == "hot":
            c.d.rectangle((c.s(x + 1), c.s(y), c.s(x + 5), c.s(y + row_h)), fill=HOT)
        col_x = x + pad
        for wrapped, (_name, col_w) in zip(lines, columns):
            ty = y + 6
            for line in wrapped:
                c.text((col_x, ty), line, 15, fg if tone != "plain" else INK)
                ty += 20
            col_x += col_w
        c.d.line(
            (c.s(x + 10), c.s(y + row_h), c.s(x + w - 10), c.s(y + row_h)),
            fill=LINE,
            width=max(1, c.s(1)),
        )
        y += row_h
    return y + 16


def quote(c: Canvas, x: int, y: int, w: int, heading: str, text: str, tone: str = "hot") -> int:
    bg, border, fg = tone_colors(tone)
    lines = c.wrap(text, 15, w - 28)
    height = 36 + len(lines) * 22
    c.rect((x, y, x + w, y + height), bg, border, radius=12, width=2 if tone == "hot" else 1)
    c.text((x + 14, y + 8), heading, 13, fg)
    ty = y + 28
    for line in lines:
        c.text((x + 14, ty), line, 15, INK if tone != "quiet" else QUIET_INK)
        ty += 22
    return y + height + 14


def card(c: Canvas, x: int, y: int, w: int, h: int, heading: str, body: str, tone: str = "plain") -> None:
    bg, border, fg = tone_colors(tone)
    c.rect((x, y, x + w, y + h), bg, border, radius=12, width=2 if tone == "hot" else 1)
    c.text((x + 12, y + 10), heading, 14, fg)
    ty = y + 34
    for line in c.wrap(body, 14, w - 24):
        c.text((x + 12, ty), line, 14, INK if tone != "quiet" else QUIET_INK)
        ty += 20


def arrow(c: Canvas, x0: int, y: int, x1: int, color=HOT) -> None:
    c.line((x0, y), (x1 - 8, y), color, 2)
    c.d.polygon(
        [(c.s(x1), c.s(y)), (c.s(x1 - 9), c.s(y - 5)), (c.s(x1 - 9), c.s(y + 5))],
        fill=color,
    )


def overview() -> None:
    c = Canvas(960, 620)
    y = title(c, "这块番茄地怎么醒：先记下来，再决定要不要推理")
    c.text((24, y), "深色是这一步在走的路。灰色是旁边的路，这一眼先不走。", 14, MUTED)
    y += 28

    card(c, 24, y, 150, 78, "老张", "只跟东边这一块番茄地说话", "plain")
    arrow(c, 178, y + 38, 214)
    card(c, 214, y, 250, 78, "待办", "说话、到点、点头，都先记在这里。记完就可以返回。", "hot")
    arrow(c, 468, y + 38, 504)
    card(c, 504, y, 200, 78, "控制面", "一次只醒一个。醒来先分流，还没叫模型。", "hot")
    arrow(c, 708, y + 38, 744)
    card(c, 744, y, 192, 78, "要发给老张的话", "另写一张。没有新话，这里就是空的。", "green")

    y += 100
    c.text((24, y), "分流只有这几种。醒来不等于都要推理。", 14, MUTED)
    y += 24
    y = steps(
        c,
        24,
        y,
        [
            ("·", "需要推理", "hot"),
            ("·", "按规则提醒", "green"),
            ("·", "不必再处理", "quiet"),
            ("·", "按上次结果重做", "brown"),
            ("·", "接着上次挂起的事继续", "green"),
        ],
        gap=10,
    )

    card(c, 24, y, 300, 110, "定时提醒", "安全间隔、清晨检查先记在这里。没到点，待办是空的。到点才写进待办，自己不叫模型。", "plain")
    card(c, 340, y, 290, 110, "记忆", "只留记号：今夜降温说过没有，这次安全间隔说过没有。地块和亩数用的时候再读。", "plain")
    card(c, 646, y, 290, 110, "天气档案", "一天天的雨由控制面追加。临时容器只能读一份副本，不能自己记昨天。", "plain")

    y += 126
    card(
        c,
        24,
        y,
        912,
        86,
        "临时容器",
        "只有老张问这几天的雨、模型当场写了脚本，才把脚本放进去。没有网络，档案只读，跑完就关。叶子、浇水、打药不走这里。兑药的 40 毫升、60 升在控制面里算。",
        "quiet",
    )
    c.save("overview.png")


def scene_a() -> None:
    c = Canvas(960, 760)
    y = title(c, "场景 A  三句一批；后到的那句单独回答")
    y = kicker(c, 24, y, "这一轮：先领走已经排好的三句")
    y = steps(
        c,
        24,
        y,
        [("1", "三句并成一批", "hot"), ("2", "需要推理", "hot"), ("3", "只写一条要发给老张的话", "green")],
    )
    y = table(
        c,
        24,
        y,
        912,
        "待办",
        [("老张说的话", 700), ("状态", 180)],
        [
            (["叶子看着发黄", "处理中"], "hot"),
            (["要不要浇水", "处理中"], "hot"),
            (["剩下的那瓶药还能不能用", "处理中"], "hot"),
            (["明天早上能进地打药吗？", "待处理"], "quiet"),
        ],
    )
    c.text((36, y - 8), "最后这句是领走之后才到的，所以还停在待办里，不折进这一批。", 13, MUTED)
    y += 16
    y = quote(
        c,
        24,
        y,
        912,
        "要发给老张的话 · 一条",
        "老张，就这块番茄地：叶子发黄先别加药，也先别用剩下的那瓶。土不干就先不浇，等安全间隔过了再看。",
        "green",
    )
    y = kicker(c, 24, y, "下一轮：后到的那句自己走")
    y = steps(
        c,
        24,
        y,
        [("4", "只领这一句", "hot"), ("5", "需要推理", "hot"), ("6", "回答能不能进地", "green")],
    )
    y = table(
        c,
        24,
        y,
        912,
        "待办",
        [("老张说的话", 700), ("状态", 180)],
        [
            (["先到的三句", "已完成"], "quiet"),
            (["明天早上能进地打药吗？", "处理中"], "hot"),
        ],
    )
    quote(
        c,
        24,
        y,
        912,
        "要发给老张的话 · 另一条",
        "老张，明天早上先别进地打药。安全间隔还没过，叶子发黄也不要再加药。",
        "green",
    )
    c.save("a.png")


def scene_b() -> None:
    c = Canvas(960, 560)
    y = title(c, "场景 B  清晨看过，决定不说话")
    y = steps(
        c,
        24,
        y,
        [("1", "到点写成待办", "hot"), ("2", "需要推理", "hot"), ("3", "要发给老张的话是空的", "green"), ("4", "下一次清晨还排着", "plain")],
    )
    y = table(
        c,
        24,
        y,
        912,
        "定时提醒",
        [("要看的事", 560), ("现在", 320)],
        [
            (["清晨看天气和这块番茄地", "这一次已经到点，写进了待办"], "hot"),
            (["下一次清晨检查", "还在等，明天再看"], "plain"),
        ],
    )
    y = table(
        c,
        24,
        y,
        912,
        "待办",
        [("内容", 700), ("状态", 180)],
        [(["清晨看天气和这块番茄地", "已完成"], "hot")],
    )
    row = y
    quote(c, 24, row, 440, "这一轮", "需要推理。可以叫模型。模型自己决定不发。", "hot")
    quote(c, 484, row, 452, "要发给老张的话", "没有。这一轮保持沉默。", "quiet")
    c.save("b.png")


def scene_c() -> None:
    c = Canvas(960, 700)
    y = title(c, "场景 C  今夜降温只说一次")
    y = kicker(c, 24, y, "第一次到点")
    y = steps(
        c,
        24,
        y,
        [("1", "到点写成待办", "hot"), ("2", "需要推理", "hot"), ("3", "说出今夜降温", "green"), ("4", "记住已经说过", "plain")],
    )
    y = quote(
        c,
        24,
        y,
        912,
        "要发给老张的话",
        "老张，今夜这块番茄地会降到 8°C。已经打上的药别再叠一遍，明天先别进地打第二遍。",
        "green",
    )
    card(c, 24, y, 912, 64, "记忆", "今夜降温已经说过。预报还是这一场。", "plain")
    y += 80
    y = kicker(c, 24, y, "同一场再到期")
    y = steps(
        c,
        24,
        y,
        [("5", "又写成一条待办", "hot"), ("6", "不必再处理", "quiet"), ("7", "叫模型 0 次", "quiet")],
    )
    y = table(
        c,
        24,
        y,
        912,
        "待办",
        [("内容", 700), ("状态", 180)],
        [
            (["第一次的降温提醒", "已完成"], "quiet"),
            (["看夜里会不会降温", "已完成"], "hot"),
        ],
    )
    quote(c, 24, y, 560, "要发给老张的话", "没有新的一句。上面那句还是仅有的一条。", "quiet")
    card(c, 600, y, 336, 86, "定时提醒", "周期性检查还在。下一次到期再看，这一场不会再说。", "plain")
    c.save("c.png")


def scene_d() -> None:
    c = Canvas(960, 860)
    y = title(c, "场景 D  兑药在控制面里算；点头之后才发送")
    y = kicker(c, 24, y, "方案先挂起。浇水在旁边先回答。")
    y = steps(
        c,
        24,
        y,
        [("1", "需要推理", "hot"), ("2", "控制面算出剂量", "green"), ("3", "等老张点头", "hot"), ("4", "浇水先回答", "green")],
    )
    card(c, 24, y, 560, 92, "控制面里的公式", "2 亩，1500 倍，每亩 30 升水。用药 40 毫升，兑水 60 升。", "green")
    card(c, 600, y, 336, 92, "临时容器", "这一轮不进去。公式不是模型当场写的脚本。", "quiet")
    y += 108
    y = table(
        c,
        24,
        y,
        912,
        "要发给老张的话",
        [("内容", 700), ("状态", 180)],
        [
            (["打药方案：40 毫升、60 升。先别打，等你点头。", "等老张点头"], "hot"),
            (["今天下午先别浇。土还偏湿，药的安全间隔也没过。", "已写好"], "green"),
        ],
    )
    c.text((36, y - 8), "浇水问的是「今天下午能浇水吗」。挂起的方案还在，没有被清掉。", 13, MUTED)
    y += 18
    y = kicker(c, 24, y, "点头写成一条新的待办，下一轮才发送")
    y = steps(
        c,
        24,
        y,
        [("5", "老张点头，记进待办", "hot"), ("6", "接着上次挂起的事继续", "green"), ("7", "控制面发送", "hot")],
    )
    y = table(
        c,
        24,
        y,
        912,
        "待办",
        [("内容", 700), ("状态", 180)],
        [
            (["给这块番茄地出一个打药方案", "已完成"], "quiet"),
            (["今天下午能浇水吗", "已完成"], "quiet"),
            (["老张点头，可以发送", "处理中"], "hot"),
        ],
    )
    quote(c, 24, y, 912, "要发给老张的话 · 发送之后补的一句", "方案已经发给你了。凭据只在控制面发送时看一眼，不进这句话，也不进临时容器。", "green")
    c.save("d.png")


def scene_e() -> None:
    """Redraw E with a continuous y. The first version saved too early; this replaces it."""
    c = Canvas(960, 820)
    y = title(c, "场景 E  做到一半退出，同一句不会送两次")
    y = kicker(c, 24, y, "第一次：刚领走，还没开始想，进程就退出")
    y = steps(
        c,
        24,
        y,
        [("1", "领走", "hot"), ("2", "进程退出", "hot"), ("3", "待办还在", "brown"), ("4", "重新做完", "green")],
    )
    y = table(
        c,
        24,
        y,
        912,
        "待办 · 退出的那一刻",
        [("老张说的话", 700), ("状态", 180)],
        [(["今晚降温的事，提醒我一声", "处理中"], "hot")],
    )
    y = quote(
        c,
        24,
        y,
        912,
        "重新做完之后的那一句",
        "老张，今夜这块番茄地会降温，已经打上的药别再叠一遍。退出时这句话还不存在。做完之后也只有这一条。",
        "green",
    )
    y = kicker(c, 24, y, "第二次：话已经写好，还没标记完成，进程又退出")
    y = steps(
        c,
        24,
        y,
        [("5", "话已写下", "green"), ("6", "进程退出，待办仍是处理中", "brown"), ("7", "按上次结果重做", "brown"), ("8", "叫模型 0 次", "quiet")],
    )
    y = table(
        c,
        24,
        y,
        912,
        "待办 · 第二次退出的那一刻",
        [("老张说的话", 700), ("状态", 180)],
        [(["明天先别打第二遍，这句送到就行", "处理中"], "hot")],
    )
    quote(
        c,
        24,
        y,
        912,
        "要发给老张的话",
        "老张，明天先别打第二遍。退出前已经写下。重做时沿用这一句，不会再写第二条。",
        "green",
    )
    c.save("e.png")


def scene_f() -> None:
    c = Canvas(960, 720)
    y = title(c, "场景 F  安全间隔没到就不动；到了按规则说一次")
    y = kicker(c, 24, y, "现在：离 48 小时还早")
    y = steps(c, 24, y, [("1", "看一次定时提醒", "plain"), ("2", "写成待办 0 条", "quiet")])
    y = table(
        c,
        24,
        y,
        912,
        "定时提醒",
        [("要看的事", 560), ("现在", 320)],
        [(["番茄地安全间隔", "还没到点"], "quiet")],
    )
    y = quote(c, 24, y, 912, "待办", "空的。没到点，不把提醒写成待办。", "quiet")
    y = kicker(c, 24, y, "时钟拨过安全间隔")
    y = steps(
        c,
        24,
        y,
        [("3", "到点写成一条待办", "hot"), ("4", "按规则提醒", "green"), ("5", "叫模型 0 次", "quiet"), ("6", "再看一次：不必再处理", "quiet")],
    )
    y = quote(
        c,
        24,
        y,
        912,
        "要发给老张的话 · 只此一条",
        "老张，这块番茄地的安全间隔过了，可以进地。剩下的那瓶仍按原倍数，别加量。",
        "green",
    )
    quote(
        c,
        24,
        y,
        912,
        "再看一次",
        "定时提醒再写成一条待办：「地里没有新变化，再看一次安全间隔」。分流是不必再处理。叫模型 0 次。没有第二句。",
        "quiet",
    )
    c.save("f.png")


def scene_g() -> None:
    c = Canvas(960, 560)
    y = title(c, "场景 G  降温说过了，到点也不再推理")
    y = steps(
        c,
        24,
        y,
        [("1", "记忆里已经说过", "plain"), ("2", "到点写成待办", "hot"), ("3", "不必再处理", "quiet"), ("4", "叫模型 0 次", "quiet")],
    )
    card(c, 24, y, 912, 70, "记忆", "今夜降温已经告诉过老张。预报没有变。", "plain")
    y += 86
    y = table(
        c,
        24,
        y,
        912,
        "待办",
        [("内容", 700), ("状态", 180)],
        [(["再看一眼今夜降温", "已完成"], "hot")],
    )
    row = y
    quote(c, 24, row, 560, "这一轮", "不必再处理。事情没有丢，但不再推理。", "quiet")
    quote(c, 600, row, 336, "要发给老张的话", "0 条。", "quiet")
    c.save("g.png")


def scene_h() -> None:
    c = Canvas(960, 860)
    y = title(c, "场景 H  今天的雨由控制面记下；脚本只在临时容器里算")
    y = kicker(c, 24, y, "到点：补档案，不另开待办")
    y = steps(
        c,
        24,
        y,
        [("1", "没到点，档案还是 4 天", "quiet"), ("2", "到点，控制面补上今天", "hot"), ("3", "待办仍是空的", "quiet")],
    )
    y = table(
        c,
        24,
        y,
        912,
        "天气档案",
        [("日期", 180), ("最低温", 160), ("雨", 180), ("谁写下的", 360)],
        [
            (["12-01", "14°C", "0 毫米", "原来就在"], "quiet"),
            (["12-02", "9°C", "6 毫米", "原来就在"], "quiet"),
            (["12-03", "7°C", "18 毫米", "原来就在"], "quiet"),
            (["12-04", "11°C", "4 毫米", "原来就在"], "quiet"),
            (["12-06", "8°C", "12 毫米", "这一次由控制面补上"], "hot"),
        ],
    )
    y = quote(c, 24, y, 912, "待办", "空的。补天气档案不叫模型，也不另开一条待办。", "quiet")
    y = kicker(c, 24, y, "然后老张问：看看这几天的雨，这块地还要不要进。")
    y = steps(
        c,
        24,
        y,
        [("4", "需要推理", "hot"), ("5", "模型写脚本", "hot"), ("6", "临时容器只读着算", "brown"), ("7", "话由控制面来写", "green")],
    )
    card(c, 24, y, 440, 110, "临时容器", "没有网络。只能读档案的副本。跑完就关。凭据不在里面。", "brown")
    card(c, 480, y, 456, 110, "交回来的数", "5 天，下雨 4 天，累计 40 毫米。容器不发送。", "plain")
    y += 126
    quote(
        c,
        24,
        y,
        912,
        "要发给老张的话",
        "老张，档案里 5 天，下雨 4 天，累计 40.0 毫米。今天也有雨，先别进地。",
        "green",
    )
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
