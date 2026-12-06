# 唤醒不等于推理——个人 Agent 的控制面、分流与执行环境

演示是教材。先跑 `python3 -m desk demo all --stub`，看老张这一块番茄地里发生的八件事，再回来对文件。要对着同一场数据看，另开终端跑 `python3 -m desk dashboard`，打开 http://127.0.0.1:8765 。

这是他的个人 agent：只照料东边这一块地、这一季番茄。不是植保百科，也不是一套农事中台。

## 1. 三层

唤醒之后先分流。推理只是其中一种跑法。模型当场写的代码不是 agent 的家。

```mermaid
flowchart LR
  plot[老张的番茄地] --> host[宿主：inbox / 分流 / 记忆]
  timers[安全间隔与再看一遍] --> host
  host --> worker[一个 worker]
  worker --> route[先分流]
  route --> quiet[不叫模型]
  route --> react[react：一批一回]
  route --> resume[resume：先执行再说话]
  react --> hostTool[宿主工具：已审过的兑药公式]
  react --> sandbox[短命容器：模型现写的天气脚本]
  timers --> archive[宿主档案 weather.jsonl]
  archive --> sandbox
  resume --> send[宿主上批准后发送]
  quiet --> sleep[继续睡]
  send --> sleep
```

| 你在演示里看见的 | 指这里 |
| --- | --- |
| 事件没丢、一次只醒一个 | `desk/inbox.py`，`desk/worker.py` |
| 没到点不动，到点才写入 | `desk/timer.py` |
| 先分流，很多事件不叫模型 | `desk/route.py` |
| 一批一回、挂起后再说话、崩溃重放 | `desk/run.py` |
| 兑药公式，在宿主上算 | `desk/dosage.py` |
| 天气档案只在宿主上追加 | `desk/archive.py` |
| 模型写的脚本，短命容器 | `desk/sandbox.py` |
| 方案发给老张要批准，凭据只在发送时出现 | `desk/approval.py` |
| 说过的降温、过了的安全间隔 | `desk/memory.py` |
| 发不发 | `desk/outbox.py` |

八个场景在 `desk/scenarios.py`。控制流以这些文件为准。

## 2. 控制面：能睡，能醒，不丢事

个人 agent 大部分时间在睡。Always-on 说的是老张的感受：夜里降温它会出声，白天没事它不烦他。进程并不是一直在推理。William Hu 把一次醒来叫 run，把消息和工具调用的记录叫 session。见文末。

Desk 这一层只有几条规则，不再加料：

- 天气、定时器、老张的话，都只 `enqueue` 一行就返回。
- 一张 inbox，一个 worker。跑的过程中新到的话留到下一轮。
- 领取时，队首连续的用户消息并成一批。
- 崩溃以后还认 inbox 里的那一行。发出去的那句用幂等键挡住第二遍。
- 定时器不在 inbox 里。`tick` 只把到期的写进行，自己不叫模型。

场景 A 是三句话一批。场景 E 是提醒写到一半进程死了。场景 F 的前半是 48 小时安全间隔还没到，`tick` 写入 0 条。

## 3. 先分流，再决定有没有推理

事件进了 inbox，worker 领走之后第一件事是 `desk/route.py` 的 `classify`。模型还没被叫到。

| 形状 | 老张这边发生什么 | 叫模型吗 | 场景 |
| --- | --- | --- | --- |
| `react` | 三句话合成一次回复；清晨看一眼；或让模型交一段分析脚本 | 叫 | A、B、C 的第一次、D、H |
| `rule_remind` | 安全间隔到了，按规则说一句 | 不叫 | F |
| `skip` | 这场降温说过了，或间隔说过了而且地里没新变化 | 不叫 | C 的第二次、F 的再检查、G |
| `resume` | 批准回来了：先把挂起的发送做完，再补一句 | 执行不叫模型；补那句才叫 | D |
| `replay` | 同一条事件崩溃后被领回 | 不叫 | E 的后半 |

`react` 不是默认。它只是形状之一。场景 G 把这一点钉死：定时器再次到期，inbox 里有事件，分流是 `skip`，打印出来的模型调用次数是 0。测试里如果这轮碰到模型，会直接失败。

和 Super-agent 的差别放在这里，免得把它听成同一套系统。Super-agent 不让 Source 直接打到执行器。工作先按 Thread 归并，再经 Eval：并进已有的 Ticket，或另起 Assignment。Desk 故意用一张扁平 inbox，好让分流的几种形状能在一次分享里指出来。它不是 Super-agent，也没有把 Thread、Ticket、Eval、Source、Assignment 做成自己的类型。

## 4. 执行环境：谁写的，会碰什么

边界不是有没有状态。边界是谁写的这段代码，以及在跑之前能不能审它所碰的东西。

留在宿主上的：

- 开发者写好的工具。`look_plot` 读地块。`calc_dosage` 是仓库里的公式：2 亩、1500 倍、每亩 30 升水，算出用药 40 毫升、兑水 60 升。场景 D 用它起草方案，不进容器。
- inbox、outbox、定时器、分流、循环。
- 天气档案 `world/weather.jsonl`。供应商只能查今天和未来 7 天。昨天的雨不能靠沙箱醒着才记得。场景 H 里，到期的 `tick` 在宿主上把今天的实况追加一行，不叫模型，也不写 inbox。

进短命容器的，是模型当场写的、或其它来路不可信的代码。场景 H 里模型交一段 Python，去数档案里的雨。宿主把档案的只读副本挂进去，然后：

```text
docker run --rm --network none --read-only --tmpfs /tmp \
  -e LANG=C.UTF-8 -e PATH=/usr/local/bin:/usr/bin:/bin \
  -v "$work:/work:ro" -w /work \
  python:3.12-alpine python -I -B /work/analyze.py
```

环境变量只有 `LANG` 和 `PATH`。没有网，没有发送凭据，没有模型密钥。进程超时后停掉，`--rm` 把容器扔掉。结果交回宿主。话由宿主写进 outbox。容器不发送。

`--stub` 不要求本机有 Docker。它走同一个执行器接口，用同一段脚本、同一份只读档案、同样剥掉的环境把故事跑完。桩不是隔离边界。隔离边界是上面这条 `docker run`。没有 daemon 时，测试跳过真正的容器，不因此失败。

真系统里，不可信代码的工作区可以睡眠，下次接着用。这个演示不实现那台睡眠的虚拟机。这里的容器跑完就没了。

批准仍在宿主上。`deliver_plan` 第一次调用就结束这一轮，session 停在 `awaiting_approval`。`desk approve` 只往 inbox 写一条事件。下一轮的形状是 `resume`：`execute_send` 在宿主上读凭据、写下送达记录、立刻丢掉凭据，然后模型才补一句「已经发给你了」。凭据不进 session，也不进容器。场景 D 在方案挂着的时候，老张问今天下午能不能浇水。worker 没有被堵住，先用旁边的 session 回答。

## 5. 记忆

只留不能再查的指针。地块、亩数、稀释倍数都在 `world/plot.json`，用的时候再读。一天天的雨在 `world/weather.jsonl`，也在宿主上，不在容器里维护。

- `instructions.md`：只看这一块地、这一季番茄。
- `notes.md`：坐果、怕夜里降温、那瓶不要加量。
- `told.jsonl`：`forecast:cool-night`、`safety:spray-1`。
- `progress.json`：有没有方案还在等批准。

场景 C 第二次、场景 G，靠的都是 `forecast:cool-night` 还在、预报 id 没变。

## 6. 两个对照

Grok Bot 把「没事不要出声」做成产品脾气：人看到的是一个还在的 Bot，不是一轮聊完就散的窗口。Desk 里对应的是早检可以跑完而 outbox 不加行（场景 B），以及说过的降温不再说（场景 G）。界面上的 Status、Preview、Takeover 这里没有。

Super-agent 的分流比一张扁平表更有主张，术语见第 3 节。Desk 停在「先分类，再决定要不要推理」。

构建时也按这个顺序看代码：先让它睡得着、丢不了事；再写 `route.py`；然后把 `react`、`resume`、`replay` 分开；最后才把模型写的脚本放进短命容器。

## 7. 八个场景

| | 命令 | 必须看见 |
| --- | --- | --- |
| A | `python3 -m desk demo burst --stub` | 三句，一次 `react`，一条回复；后到的留下一轮 |
| B | `python3 -m desk demo quiet --stub` | 有 run，`模型调用` 大于 0，给老张的消息 0 条 |
| C | `python3 -m desk demo notify --stub` | 一条降温提醒，指针 `forecast:cool-night`；再来一次是 `skip`，模型调用 0 |
| D | `python3 -m desk demo defer --stub` | 方案挂起；先回答浇水；批准是新事件；`resume` |
| E | `python3 -m desk demo crash --stub` | 同一条还在；`replay` 时模型调用 0；outbox 行数是 1 |
| F | `python3 -m desk demo timer --stub` | 48 小时没到，tick 为 0；到点 `rule_remind` 且模型调用 0；再说一次是 `skip` |
| G | `python3 -m desk demo nomodel --stub` | tick 写入 1 条；`skip`；模型调用 0；消息 0 条 |
| H | `python3 -m desk demo sandbox --stub` | tick 在宿主上追加今天的雨；模型脚本进容器，环境只有 `LANG` 和 `PATH`，网络 none；话由宿主写进 outbox |

## 来源

- William Hu，*Building always-on agents*，Anthropic，2026-11-13。  
  <https://claude.com/resources/articles/building-always-on-agents>
- xAI，*Designing Grok Bot for a world of persistent agents*，2026-09-03。  
  <https://grok.com/news/designing-grok-bot>

没有整段引用。老张这块地里的控制流，以这个仓库的代码为准。
