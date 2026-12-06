# Desk

老张东边一块番茄地的个人 agent。演示是教材，文章是索引：[唤醒不等于推理](article.md)。

它大部分时间在睡。醒来先看这条事件该不该推理。兑药在一个短命沙箱里算。把打药方案发给老张，要等他点头，发送凭据不进沙箱，也不进对话记录。

不是植保问答，也不是一套农事平台。只有这一个农民、这一块地、这一季番茄。

## 环境

Python 3.11+。跑演示不用第三方包。

```bash
cp .env.example .env
python3 -m desk demo all --stub
```

`OPENAI_BASE_URL`、`OPENAI_API_KEY`、`OPENAI_MODEL` 指向任何兼容 Chat Completions 的接口。密钥留空就全部走 stub。有密钥时同一条命令会打到接口；要稳定复现，加上 `--stub`。

`DESK_OUTBOUND_TOKEN` 只在 `desk/approval.py` 的 `execute_send` 里读。留空时用进程内占位符。沙箱子进程拿不到它。

## 观察页

日志是跑完再读的。观察页把同一场 `data/` 摊开，大约每秒刷新。它不跑 worker，也不叫模型。

```bash
python3 -m desk dashboard
```

浏览器打开 http://127.0.0.1:8765 。再开一个终端跑 `python3 -m desk demo all --stub`，或只跑一场。每次分流写在 `data/<场>/observe.jsonl`，页面读它，也读地块、inbox、定时器、outbox 和送达记录。

每场的时间线按发生顺序留着。

- A `burst`：两条 `react`。第一条模型调用大于 0，outbox 是发给老张。后到的那句是下一条。
- B `quiet`：`react`，模型调用大于 0，结果是保持沉默。给老张的消息是 0 条。
- C `notify`：第一次 `react` 并发出消息。同一预报再来是 `skip`，模型调用 0。
- D `defer`：`calc_dosage` 在宿主上算出 40 毫升、60 升，然后请求批准，宿主送达 0。浇水那句是旁边的 `react`。批准之后 `resume`，宿主送达变成 1。
- E `crash`：恢复之后有一条 `replay`，模型调用 0。同一句 outbox 仍然是 1 条。
- F `timer`：先有一条 tick 未到期、写入 0。到期的 tick 才写入。接着 `rule_remind`，模型调用 0。再说一次是 `skip`。
- G `nomodel`：tick 把事件写入 inbox。分流是 `skip`，模型调用 0，没有新消息。
- H `sandbox`：没到点的 tick 不记今天。到期的 tick 把今天的雨追加进宿主档案，不进 inbox。模型现写的脚本进短命容器，环境只有 `LANG` 和 `PATH`，网络 none。话由宿主写进 outbox。凭据不出现在页面上。

## 八件事

每场结束有一行「要看的」。`[名字] 通过` 只表示这些观察成立。

### A 三句话一次回复

```bash
python3 -m desk demo burst --stub
```

老张连发：叶子发黄、要不要浇水、剩下的那瓶还能不能用。worker 先领取这三句，一次 `react`，一条回复。领取之后才到的那句仍是 pending，下一轮才回。

指 `desk/inbox.py` 的 `claim_batch`。

### B 清晨没有新风险

```bash
python3 -m desk demo quiet --stub
```

早检跑了一轮，模型调用大于 0，给老张的消息是 0 条。醒了，看了，不说话。

指 `desk/run.py` 里对 `check=forecast` 且没有新指针时的不投递。

### C 降温只说一次

```bash
python3 -m desk demo notify --stub
```

今夜降到 8°C，会碰到已经打上的药。说一次，记忆里留下 `forecast:cool-night`。同一场预报再来，分流是 `skip`，模型调用 0，不再发。

指 `desk/route.py` 的 `_forecast`，和 `memory/told.jsonl`。

### D 方案挂起，浇水先答

```bash
python3 -m desk demo defer --stub
```

老张要打药方案。兑药公式在这一场里就算完：2 亩、1500 倍、每亩 30 升水，用药 40 毫升、兑水 60 升。这是 `desk/dosage.py`，在宿主上跑。`deliver_plan` 结束这一轮，送达记录还是空的。他接着问今天下午能不能浇水，先得到「先别浇」，挂起的方案还在。批准写成一条新的 inbox 事件，下一轮是 `resume`：先发送，再补一句。

拒绝是 `python3 -m desk deny <批准号>`，然后 `work`。场景本身走批准。

指 `desk/approval.py`。

### E 提醒不能送两次

```bash
python3 -m desk demo crash --stub
```

降温提醒领走之后进程退出，inbox 里那条还在。另一句已经写入 outbox、还没 ack 时再退出：新 worker 领回同一条，分流 `replay`，模型调用 0，这一句的 outbox 行数是 1。

指 `desk/worker.py` 的租约，和 `desk/outbox.py` 的幂等键。崩溃场景里租约是 0 秒，平时 `work` 是 30 秒。

### F 安全间隔

```bash
python3 -m desk demo timer --stub
```

间隔是 48 小时。没到点时 `tick` 写入 0 条。把时钟拨过到期点，写入 1 条，`rule_remind`，模型调用 0，告诉老张可以进地。再说一次，地里没有新变化，分流 `skip`，还是不叫模型。

指 `desk/timer.py` 的 `tick`，和 `desk/route.py` 的 `_safety`。

### G 再响一次也不推理

```bash
python3 -m desk demo nomodel --stub
```

`forecast:cool-night` 已经告诉过他，预报 id 没变。定时器到期，tick 仍然写入 inbox（事件不丢）。分流 `skip`。模型调用次数是 0。没有新消息。

测试 `test_repeat_forecast_does_not_call_the_model` 换成一个一调用就失败的模型，用来钉死「没碰到模型」。

指 `desk/route.py`。

### H 模型写脚本，容器里算雨

```bash
python3 -m desk demo sandbox --stub
```

档案里先有四天。没到点，tick 不动。到期之后，宿主把今天的雨追加进 `world/weather.jsonl`，inbox 不加行。老张问这几天的雨。模型交一段 Python。`--stub` 用桩执行这段脚本，不要求本机有 Docker。隔离边界是 `docker run --rm --network none`，环境只有 `LANG` 和 `PATH`，档案只读挂上。脚本交回：5 天里 4 天下雨，累计 40 毫米。容器扔掉。这句话由宿主写进 outbox。

指 `desk/archive.py` 和 `desk/sandbox.py`。批准仍看场景 D，`desk/approval.py`。

## 单步

```bash
python3 -m desk init
python3 -m desk enqueue "叶子看着发黄"
python3 -m desk work --once --stub
python3 -m desk status
```

`enqueue`、`tick`、`approve`、`deny` 都不叫模型。只有 `work` 会，而且还要先看分流。

## 测试

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

不需要密钥，也不需要 Docker。`tests/test_llm.py` 用本机假接口检查客户端把请求发到 `OPENAI_BASE_URL`。真正的 `docker run` 只在本机有 daemon 且已有 `python:3.12-alpine` 时才跑，否则跳过。

## 目录

```text
desk/scenarios.py     八个故事
desk/route.py         先分流
desk/inbox.py         事件表
desk/worker.py        一把锁
desk/run.py           几种跑法
desk/timer.py         到期才写入
desk/dosage.py        写好的兑药公式，在宿主上算
desk/archive.py       天气档案，只在宿主上追加
desk/sandbox.py       模型脚本的短命容器
desk/approval.py      批准后才发送
desk/outbox.py        给老张的消息
desk/memory.py        指针
desk/world.py         这一块番茄地
desk/observe.py       把分流和沙箱记进 data/
desk/dashboard.py     本机观察页
article.md            对着演示写的索引
```

运行数据在 `data/`，已忽略。

## 许可

[MIT](LICENSE)
