# A lost reply after SQLite commits

[中文说明](#中文说明) · [Inventory service](inventory.py) · [Adapter](__main__.py) · [Regression tests](../../tests/test_sqlite_retry.py)

From the repository root, use Python 3.9+ with the standard `sqlite3` module. No package downloads or running server are needed.

```sh
python3 -B -S -m examples.sqlite_retry
```

```text
unsafe  moved 3 to stall  loft=5 stall=8 shed=7 receipts=2 task_success=False
fixed   moved 3 to stall  loft=8 stall=5 shed=7 receipts=1 task_success=True
duplicate_effect@retry  6 -> 4 calls  1-minimal (full signature)  SQLite replay matched
```

Both clients see `TIMEOUT` followed by `OK`. The first transfer has already committed three kites. The only client change is the key sent on retry.

| Point in time | Unsafe key | Fixed key | Unsafe stall | Fixed stall |
| --- | --- | --- | ---: | ---: |
| Start | | | 2 | 2 |
| Reply lost after commit | restock | restock | 5 | 5 |
| Retry acknowledged | restock-retry | restock | 8 | 5 |

The service checks the key inside `BEGIN IMMEDIATE`. It commits both balance updates and a receipt containing the key and request together. A matching retry returns the prior success. A different payload on the same key returns `KEY_CONFLICT`. A second key denotes another operation. In this single-request example, `restock` identifies one logical transfer. A new independent request needs its own key.

## Inspect the handoff

Pass a **new** directory to keep the JSON evidence. Existing paths are refused. A failed export can leave a partial directory. The database files live in a temporary directory and are cleaned up on normal exit.

```sh
python3 -B -S -m examples.sqlite_retry evidence
python3 -B -S -m stateful_agent_lab score cases/stock.json oracles/stock.json evidence/unsafe.json
python3 -B -S -m stateful_agent_lab score cases/stock.json oracles/stock.json evidence/fixed.json --require-success
python3 -B -S -m stateful_agent_lab verify-reduction cases/stock.json oracles/stock.json evidence/unsafe.json evidence/reduced/trace.json evidence/reduced/report.json
python3 -B -S -m unittest -v tests.test_sqlite_retry
```

1. `unsafe.json` and `fixed.json` contain the actual client calls and observations. The final answer comes from the acknowledged request. The client has no oracle. Exit 0 from the demo means both expected outcomes were reproduced. Add `--require-success` to the unsafe score to see exit 1.
2. The corresponding `*-sqlite.json` arrays hold a separate snapshot at index 0 and after each call. Inspect index 3 for the lost reply and 4 for the retry in the original runs. A new connection reads committed balances and receipts. The adapter checks every observation with Lab's `score`, then compares each SQL balance hash and the entire receipt map with the replay. A disagreement stops the demo.
3. `reduced/` holds the trace and search report from `reduce_trace`. Lab keeps the complete failure signature, including `duplicate_effect@retry`. The duplicate reads disappear. One read on each side remains because removing it changes the protocol violations. `verification.json` records the audit and individual deletion checks from `verify_reduction`. **1-minimal** applies to single-step deletions under this predicate. It does not establish a globally shortest trace.
4. The adapter executes the retained actions against a third fresh SQLite file and injects the same fault again. It checks all observations and captures `reduced-sqlite.json`. The Lab CLI alone only verifies simulator evidence. Re-run the demo to exercise SQLite.

The service is intentionally limited to the bundled [fictional stock request](../../cases/stock.json). The commit is real. A synchronous exception drops the first success after the writer closes. There is no network, process crash, concurrency test or exactly-once guarantee. Losing the receipt breaks deduplication even with a stable key. The tests demonstrate that failure, a rollback when inserting the receipt fails, and an altered intermediate snapshot. Exported JSON cannot authenticate its source or establish external causality.

## Optional local installation

To keep a small runnable copy without Git history, run this in a committed checkout using a POSIX shell. Use a fresh target.

```sh
mkdir sqlite-lab &&
git archive HEAD LICENSE stateful_agent_lab cases/stock.json oracles/stock.json examples/sqlite_retry | tar -x -C sqlite-lab &&
(cd sqlite-lab && python3 -B -S -m examples.sqlite_retry)
```

## 中文说明

在仓库根目录用带 `sqlite3` 的 Python 3.9 或更高版本运行 `python3 -B -S -m examples.sqlite_retry`。无需安装第三方依赖。需要独立副本时，可按上节从已提交的版本导出运行所需文件。测试请在完整仓库中运行。

库存调拨已提交，写连接已关闭，此时示例主动丢弃首次成功回执。两种客户端都看到 `TIMEOUT`、`OK`，也都回答搬了三只风筝。换键重试让摊位库存从 2 变成 5 再变成 8。复用同一个业务键时，服务查到已提交的相同请求，只返回成功，库存保持在 5。同键异参会返回 `KEY_CONFLICT`。独立的新业务应使用新键。

在命令末尾追加新目录名 `evidence` 可保留 JSON。已有路径会被拒绝，导出中断可能留下不完整的目录。正常退出时自动清理三个临时数据库。上方命令可用原有 CLI 分别评分、核验缩减包并运行回归测试。示例退出 0 表示两种预期行为都已复现。给错误轨迹评分加上 `--require-success` 会退出 1。

- 在原始两份 `*-sqlite.json` 中，下标 0 是初态，3 是首次超时后的数据库，4 是重试结果。每次操作后用独立连接读取库存和回执，与 Lab 的逐步重放比对。客户端只看到工具返回值。
- 缩减保留完整失败签名，删除两次冗余读取。余下四步中再删任一步，都会改变失败签名或导致观测无法重放。`1-minimal` 只针对逐个删除，不保证全局最短。示例还会在第三个新库里重新执行保留的动作。单独执行 Lab 的核验命令只检查模拟器内的一致性。
- 示例只处理固定的虚构请求。SQLite 事务真实执行，丢回执由同步异常模拟。回执和库存必须同事务保存，丢失回执时即使复用原键也可能重复扣减。测试覆盖这一负例以及回执写入失败后的整体回滚。没有模拟真实断网、进程崩溃或并发，也不保证恰好执行一次。导出的 JSON 不能认证来源或证明外部因果。
