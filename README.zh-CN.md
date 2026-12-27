# Stateful Agent Lab

[English](README.md) · [协议与字段说明](docs/protocol.md) · [MIT 许可](LICENSE)

这是一个多步工具调用的离线实验。每次回放都从同一份初始状态开始，逐步执行动作，再检查最终状态和操作过程。只需 Python 3.9 及以上版本和标准库。任务、人物、数据和轨迹均为原创虚构内容。

**一次超时，三种结果。** 摊位需要补 3 只风筝。第一次调拨已生效，回执却丢失了。沿用同一请求键重试，模拟器会返回缓存的成功结果。换键重发，仓库又会少 3 只。下表中的三条轨迹都回答了同一句话 `moved 3 to stall`。

| 轨迹 | 阁楼 | 摊位 | 储物间 | 答案匹配 | 任务成功 |
| --- | ---: | ---: | ---: | --- | --- |
| [只给答案](examples/stock-claim.json) | 11 | 2 | 7 | 是 | 否 |
| [同键重试](examples/stock-retry.jsonl) | 8 | 5 | 7 | 是 | 是 |
| [同键重试成功后又换键提交](examples/stock-double.jsonl) | 5 | 8 | 7 | 是 | 否 |

## 快速开始

从源码运行，无需安装、账号或模型。首次用 Git 获取仓库，之后在根目录离线执行。Windows 用户运行下面两条评分命令时，可将 `python3` 换为 `py -3`。

```sh
git clone https://github.com/mabjjack-commits/stateful-agent-lab.git
cd stateful-agent-lab
```

**先重现重复调拨。** 在交互终端单独运行这条命令，预期退出 **1**。

```sh
python3 -m stateful_agent_lab score cases/stock.json oracles/stock.json examples/stock-double.jsonl --require-success
```

看 `kite-restock` 这一行。答案正确（`Answer=yes`），但写入两次（`Writes=2`），`State`、`Rules`、`Task` 都是 `no`。`c2` 超时时已扣库存，`c3` 用原键取回缓存的成功回执。`c4` 又换新键提交，于是摊位有 8 只，目标是 5 只。

**保留原键，收到成功回执后停止写入。** 同一任务、同一份真值，换用只调拨一次的轨迹。

```sh
python3 -m stateful_agent_lab score cases/stock.json oracles/stock.json examples/stock-retry.jsonl --require-success
```

现在 `Writes=1`、`Hits=1`，四项判定均为 `yes`，退出 **0**。两次回放相互独立。去掉 `--require-success` 后，评分顺利完成就会返回 0，即使任务失败。这个示例只验证模拟器里的动作，无法证明外部系统实际执行了调拨。

### 更多命令

每个选项在同一条命令中只能出现一次，`--json` 和 `--require-success` 等开关也遵循此规则。请使用完整选项名。`--budget 4` 和 `--budget=4` 可以任选一种。两种写法混用、重复相同值或使用缩写，都会在读取输入或创建输出前返回用法错误（退出码 2）。当前没有可重复累加的选项。

```sh
python3 -m stateful_agent_lab compare
python3 -m stateful_agent_lab score cases/library.json oracles/library.json examples/library-early.json --json
python3 -m stateful_agent_lab sweep
python3 -B -S -m unittest discover -v
```

[CI](.github/workflows/ci.yml) 在 Ubuntu 上运行完整测试和回放，Windows Server 2025 与 Intel 版 macOS 15 仅检查重定向输出时的 Unicode 路径。

在 macOS 或 Linux 的临时目录生成并回放一条新轨迹。

```sh
work=$(mktemp -d)
python3 -m stateful_agent_lab play cases/calendar.json --policy careful --jsonl > "$work/run.jsonl"
python3 -m stateful_agent_lab score cases/calendar.json oracles/calendar.json "$work/run.jsonl" --require-success
```

`play` 默认输出 JSON。`score` 按文件扩展名 `.jsonl` 识别逐行格式。`score`、`compare` 和 `sweep` 均支持 `--json`。非法输入返回 2。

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

## 核对他人交付的缩减结果

按顺序提供场景、真值、原轨迹、缩减轨迹和报告。下面的只读命令使用[随项目提供的合成交接样例](examples/verification/)，不修改输入或报告。

```sh
python3 -B -S -m stateful_agent_lab verify-reduction cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl examples/verification/candidate.json examples/verification/report.json
```

校验器分别重放两条轨迹，检查是否只删除了完整步骤，再核对失败证据和整份尝试记录。默认要求完整签名。若约定只保留特定违规，由接收方明确传入原来的 `--rule` 和可选的 `--at`。报告无法自行放宽条件。若声称 `1-minimal`，校验器会独立尝试逐个删除剩余步骤。即使全部通过，仍可能存在更短的其他子序列。

返回 0 表示交接内容一致，1 表示存在矛盾，2 表示输入错误，3 表示校验预算不足。原缩减任务诚实报告预算耗尽时也可通过一致性核对，此时没有最小性结论。需要已验证的局部最小结果时，查看 `--json` 输出中的 `status` 和 `one_minimal`，应分别为 `consistent` 和 `true`。

把末尾的报告换成 `examples/verification/forged-signature.json` 可复现签名造假。把最后两个文件换成同目录下的 `partial.json` 和 `false-minimal.json` 可发现仍可删除的 `start`。给原命令加 `--budget 4` 可复现校验预算不足。详见[交接案例及边界](docs/verification.md)。校验只证明合成模拟器内的结果一致，无法认证来源，也不能证明外部操作真实发生。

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

再分发代码时请保留 [MIT 许可证](LICENSE)中的版权和许可声明。
