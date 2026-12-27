# Stateful Agent Lab

[简体中文](README.zh-CN.md) · [Protocol v1](docs/protocol.md) · [MIT](LICENSE)

A small offline experiment for multi-step tool use. Replay an explicit trace against a fresh in-memory world, then check the full final state and the path taken to reach it. Python 3.9+ and the standard library are sufficient. All tasks, entities and traces are fictional.

**A lost receipt can change the outcome.** The kite stall needs three more kites. The transfer commits, then returns `TIMEOUT`. Retrying with the same key returns the cached success. Sending a new key moves three more. All three traces below give exactly the same final answer, `moved 3 to stall`.

| Trace | Loft | Stall | Shed | Answer matches | Task succeeds |
| --- | ---: | ---: | ---: | --- | --- |
| [Claim only](examples/stock-claim.json) | 11 | 2 | 7 | yes | no |
| [Retry with the same key](examples/stock-retry.jsonl) | 8 | 5 | 7 | yes | yes |
| [Retry with the same key, then submit again with a new key](examples/stock-double.jsonl) | 5 | 8 | 7 | yes | no |

## Try it

Run from source with no installation, account or model. Fetch the repository once with Git, then work offline from its root. For the two score commands on Windows, replace `python3` with `py -3`.

```sh
git clone https://github.com/mabjjack-commits/stateful-agent-lab.git
cd stateful-agent-lab
```

**Reproduce the duplicate transfer.** Run this command separately in an interactive shell. Expect exit **1**.

```sh
python3 -m stateful_agent_lab score cases/stock.json oracles/stock.json examples/stock-double.jsonl --require-success
```

Read the `kite-restock` row. The answer matches, but `Writes` is 2 and `State`, `Rules` and `Task` are all `no`. Call `c2` committed despite the timeout. The same-key retry at `c3` returned a cached success. Submitting again with a new key at `c4` left 8 kites at the stall instead of 5.

**Keep the original key and stop writing after success.** Replay the single-transfer trace against the same scenario and oracle.

```sh
python3 -m stateful_agent_lab score cases/stock.json oracles/stock.json examples/stock-retry.jsonl --require-success
```

Now `Writes` is 1, `Hits` is 1, all four checks say `yes` and the exit code is **0**. Each replay starts fresh. Without `--require-success`, a completed evaluation exits 0 even on a failed task. These traces establish behavior in the simulator only.

### More commands

Use each option at most once per command, including switches such as `--json` and `--require-success`. Use full names. Both `--budget 4` and `--budget=4` are valid individually. Combining them, repeating even the same value, or abbreviating an option causes a usage error (exit 2) before input files are read or output is created. No current option accumulates values.

```sh
python3 -m stateful_agent_lab compare
python3 -m stateful_agent_lab score cases/library.json oracles/library.json examples/library-early.json --json
python3 -m stateful_agent_lab sweep
python3 -B -S -m unittest discover -v
```

[CI](.github/workflows/ci.yml) runs the full suite and replay on Ubuntu. Windows Server 2025 and macOS 15 Intel run only the Unicode path regression with redirected output.

Generate and replay a new trace in a temporary directory on macOS or Linux.

```sh
work=$(mktemp -d)
python3 -m stateful_agent_lab play cases/calendar.json --policy careful --jsonl > "$work/run.jsonl"
python3 -m stateful_agent_lab score cases/calendar.json oracles/calendar.json "$work/run.jsonl" --require-success
```

`play` emits JSON by default. `score` detects JSON Lines by the `.jsonl` extension. Use `--json` with `score`, `compare` or `sweep` for machine-readable reports. Invalid input exits 2.

## Shrink a failing trace

A [nine-call transfer trace](examples/reduction/stock-noisy.jsonl) includes redundant reads and a cached write. Try both searches in a fresh directory.

```sh
work=$(mktemp -d)
python3 -m stateful_agent_lab reduce cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl --output "$work/full"
python3 -m stateful_agent_lab reduce cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl --rule duplicate_effect --at c4 --output "$work/focus"
python3 -m stateful_agent_lab score cases/stock.json oracles/stock.json "$work/focus/trace.json"
```

The default search keeps five calls and preserves the final state digest, all four metrics and ordered violation evidence. The focused search keeps just `c2` and `c4`. It isolates the duplicate commit but introduces extra read and retry violations. Use `--rule` only when such changes are acceptable. The optional `--at` pins the original call ID.

Each search writes a replayable `trace.json` and an audit trail in `report.json` to a new directory. Existing paths are refused. Retained observations must still replay exactly. `--budget` bounds all scorer calls including the original (default 256, range 1–2048). A budget cutoff returns the current candidate with no minimality claim. A verified 1-minimal result means every single deletion was rejected. Shorter alternatives may exist. See [reduction semantics and a counterexample](docs/reduction.md).

## Check someone else's reduction

Supply the scenario, oracle, original trace, candidate and report explicitly. The following read-only check uses a [fixed synthetic handoff](examples/verification/).

```sh
python3 -B -S -m stateful_agent_lab verify-reduction cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl examples/verification/candidate.json examples/verification/report.json
```

The verifier replays both traces, checks that only whole calls were deleted, compares the failure and reproduces the audit. It tests every claimed single-deletion minimum independently. To check a focused bundle, repeat the intended `--rule` and optional `--at`. The report cannot choose the predicate for you.

Exit 0 confirms consistency, 1 indicates a contradiction, 2 signals invalid input and 3 means the verifier ran out of budget. An honest reducer cutoff can be consistent without any verified minimum. See [example failures, budgets and exit codes](docs/verification.md). This check cannot establish that external actions happened.

## What is measured?

- **Answer** compares a short, deliberately predictable string with the oracle label.
- **State** compares every field after replay, including unrelated items that should be preserved.
- **Rules** checks preflight and final reads, write scope, dependencies, exactly-once effects, retries and fallback. An early failed notification remains visible even if the agent later repairs the state.
- **Task** requires both State and Rules. The answer metric is independent. The `silent` control completes the work and returns an empty answer.

The [library](cases/library.json) requires a hold before notification and injects a transient busy signal. The [stockroom](cases/stock.json) loses a receipt after a commit. The [calendar](cases/calendar.json) disables the primary read tool and requires moving an event before announcing it.

| Policy | Deliberate behavior |
| --- | --- |
| `careful` | Read first, use the alternate reader on outage, retry transient failures with the same key, read again |
| `answer-only` | Derive the expected wording from the public request without calling any tool |
| `blind` | Skip the initial read |
| `impatient` | Claim success at the first failed write |
| `resend` | Repeat every acknowledged write with the same key |
| `reissue` | Repeat every acknowledged write with a fresh key |
| `silent` | Follow the careful procedure and omit the claim |

## Two reproducible experiments

**Bundled controls.** Across 21 runs, 18 answers match, 16 final states match and 10 tasks succeed. Five matching answers accompany incorrect states. Six correct states accompany rule violations. Inspect the [early library notification](examples/library-early.json) for a repaired final state with a failed dependency.

**Fault sweep.** For each workflow, enumerate three reader availability settings and five queues per write tool. This gives 75 library, 15 stock and 75 calendar configurations per policy. The seven policies run 1,155 episodes. Across the 165 configurations, `careful` and `resend` each succeed 165 times. `impatient` succeeds 9 times. These are counts over a deliberately constructed finite grid. They carry no estimate of production reliability or model accuracy.

`sweep --json` includes a replayable `first_failure` per failing pair of scenario and policy. The witness minimizes the number of injected faults plus unavailable readers, with deterministic enumeration breaking ties. Save its `scenario`, `oracle` and `trace` as separate JSON files to replay it with `score`.

## Extend and audit

Copy a scenario, edit its public request and initial state, and run `python3 -m stateful_agent_lab fingerprint cases/stock.json` with the new path. Put the resulting digest and your own expected state in a separate oracle file. See [the schema, state machines and extension checklist](docs/protocol.md).

Execution uses a closed tool registry and in-memory data. It never invokes a program supplied by a trace. The policy receives its domain, request and synchronous observations. The evaluator independently validates the expected state and recomputes all effects. Labels are distributed openly for reproducibility. This interface separation provides no sandbox against code that can read the repository.

**Evidence boundary.** Replay checks what a submitted action sequence does in this simulator. An external self-report, even with matching observations and hashes, cannot establish that any external action occurred or that a particular agent produced the trace. There are no live integrations, clocks, concurrent writers or real transactions.

Keep the copyright and permission notice from the [MIT license](LICENSE) when redistributing the code.
