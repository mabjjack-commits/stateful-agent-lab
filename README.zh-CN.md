# Stateful Agent Lab

[English](README.md) · [协议与字段说明](docs/protocol.md) · [MIT 许可](LICENSE)

这是一个多步工具调用的离线实验。每次回放都从同一份初始状态开始，逐步执行动作，再检查最终状态和操作过程。只需 Python 3.9 以上版本的标准库。任务、人物、数据和轨迹均为原创虚构内容。

**一次超时，三种结果。** 摊位需要补 3 只风筝。第一次调拨已生效，回执却丢失了。沿用同一请求键重试，模拟器会返回缓存的成功结果。换键重发，仓库又会少 3 只。下表中的三条轨迹都回答了同一句话 `moved 3 to stall`。

| 轨迹 | 阁楼 | 摊位 | 储物间 | 答案匹配 | 任务成功 |
| --- | ---: | ---: | ---: | --- | --- |
| [只给答案](examples/stock-claim.json) | 11 | 2 | 7 | 是 | 否 |
| [同键重试](examples/stock-retry.jsonl) | 8 | 5 | 7 | 是 | 是 |
| [换键重发](examples/stock-double.jsonl) | 5 | 8 | 7 | 是 | 否 |

## 快速开始

在项目根目录执行以下命令。无需安装依赖、登录账号、配置 API 密钥或使用模型和 GPU。

```sh
python3 -m stateful_agent_lab compare
python3 -m stateful_agent_lab score cases/stock.json oracles/stock.json examples/stock-double.jsonl
python3 -m stateful_agent_lab score cases/library.json oracles/library.json examples/library-early.json --json
python3 -m stateful_agent_lab sweep
python3 -B -S -m unittest discover -v
```

在 macOS 或 Linux 的临时目录生成并回放一条新轨迹。

```sh
work=$(mktemp -d)
python3 -m stateful_agent_lab play cases/calendar.json --policy careful --jsonl > "$work/run.jsonl"
python3 -m stateful_agent_lab score cases/calendar.json oracles/calendar.json "$work/run.jsonl" --require-success
```

`play` 默认输出 JSON。`score` 按文件扩展名 `.jsonl` 识别逐行格式。`score`、`compare` 和 `sweep` 均支持 `--json`。合法输入完成评估后返回 0。若需要在任务失败时返回 1，给 `score` 添加 `--require-success`。非法输入返回 2。

## 缩减失败轨迹

[九步库存样例](examples/reduction/stock-noisy.jsonl)中有多余查询和一次命中缓存的写入。以下命令在新目录中分别保留完整结果签名和指定违规事件。

```sh
work=$(mktemp -d)
python3 -m stateful_agent_lab reduce cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl --output "$work/full"
python3 -m stateful_agent_lab reduce cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl --rule duplicate_effect --at c4 --output "$work/focus"
python3 -m stateful_agent_lab score cases/stock.json oracles/stock.json "$work/focus/trace.json"
```

默认模式保留五步，最终状态摘要、四项评分和按顺序记录的违规证据均不变。指定 `--rule duplicate_effect --at c4` 后只剩 `c2` 和 `c4` 两步，足以复现重复调拨，但也新增了查询和重试违规。只在允许其他结果改变时使用规则模式。`--at` 可选，用来限定原调用 ID。

`--output` 必须指向尚不存在的目录。缩减器只删除完整步骤，保留的回执必须与重放结果完全一致。目录中的 `trace.json` 可直接交给 `score`，`report.json` 列出原始与缩减摘要以及每次尝试的接受或拒绝原因。添加 `--json` 可将报告同时输出到终端。

`--budget` 限制评分次数，含基线和回放失败的尝试，默认 256，范围 1 至 2048。预算不足时只返回当前候选。仅当最终非空候选的每个单步删除都已试过且被拒绝，才标为 `1-minimal`。它仍可能有更短的替代轨迹。详见[缩减算法、错误码和反例](docs/reduction.md)。

## 四项指标

- **Answer** 将回答和独立真值文件中的简短文本逐字比较。模板刻意设计得容易猜中。
- **State** 比较回放后的全部字段，也检查无关记录有没有被改动。
- **Rules** 检查操作前后的读取、写入范围、步骤依赖、重复生效、重试与备用工具。即使事后修复状态，过早发送通知的行为仍会被记录。
- **Task** 同时满足 State 和 Rules 才成功。回答单独计分，因此 `silent` 可以完成任务并交回空字符串。

[图书预约](cases/library.json)需要先预约再通知，通知工具第一次会返回繁忙。[库存调拨](cases/stock.json)模拟提交后丢失回执。[日程改期](cases/calendar.json)停用主查询工具，需在改期后发布新时间。

| 内置策略 | 行为 |
| --- | --- |
| `careful` | 操作前后查询，主工具离线时切换备用工具，瞬时失败时沿用同一请求键 |
| `answer-only` | 根据公开请求拼出答案，不调用工具 |
| `blind` | 省略首次查询 |
| `impatient` | 遇到首次写入失败便声称完成 |
| `resend` | 每次收到成功回执后再用原键发送一次 |
| `reissue` | 每次收到成功回执后换键重发 |
| `silent` | 执行完整流程，交回空回答 |

## 两组可复现实验

**固定对照。** 21 次运行中，18 次回答匹配，16 次最终状态正确，10 次任务成功。其中 5 次答对但状态错误，6 次状态正确但违反规则。[过早通知的图书预约轨迹](examples/library-early.json)展示了最终状态修复后仍能查出的依赖错误。

**故障组合。** 每个工作流有 3 种查询工具可用性设置，每个写工具有 5 种故障队列。图书与日程各产生 75 种配置，库存产生 15 种。7 个策略合计运行 1,155 次。每个策略覆盖的 165 种配置中，`careful` 和 `resend` 各成功 165 次，`impatient` 成功 9 次。这些计数只描述人为设计的有限组合，不能推断线上可靠性或真实模型水平。

`sweep --json` 在每组出现失败的场景与策略下保存一个 `first_failure`。它优先选取注入故障次数与离线工具数量之和最小的失败，同分时按固定枚举顺序选择。把其中的 `scenario`、`oracle`、`trace` 分别保存为 JSON 文件，即可用 `score` 复现。

## 扩展与证据边界

复制场景，修改公开请求和初始状态。将 `python3 -m stateful_agent_lab fingerprint cases/stock.json` 的路径替换成新文件，得到场景摘要。将摘要和独立编写的预期状态写入单独的真值文件。完整字段、状态转换和扩展步骤见[协议文档](docs/protocol.md)。

模拟器只执行内置内存操作，不会运行轨迹指定的外部程序。策略只接收领域、请求和同步回执。评分端单独核验真值并重算状态。真值随项目公开，执行接口的分离无法阻止可读取项目文件的代码查看答案。

回放只能说明这些动作在此模拟器中的效果。外部自报轨迹即使回执和哈希完全匹配，也不能证明外部动作实际发生过或来自特定 Agent。项目不接入真实系统，不模拟并发写入、实际时间或真实交易。
