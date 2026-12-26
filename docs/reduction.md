# Reproducing a failure with fewer calls

[English guide](../README.md) · [中文指南](../README.zh-CN.md) · [Protocol](protocol.md)

Use the reducer on synthetic traces only. It runs the same deterministic scorer as `score`. Each trial starts with a fresh world, fault queues and key cache. A reduction describes this simulator's response to a subsequence of the submitted calls. It cannot establish why a controller chose the original actions or whether any outside action occurred.

## Example

From the project root, use a fresh output path for each run.

```sh
work=$(mktemp -d)
python3 -m stateful_agent_lab reduce cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl --output "$work/full"
python3 -m stateful_agent_lab reduce cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl --rule duplicate_effect --at c4 --output "$work/focus"
python3 -m stateful_agent_lab score cases/stock.json oracles/stock.json "$work/focus/trace.json"
```

The [nine-call input](../examples/reduction/stock-noisy.jsonl) contains redundant reads and a cached write. The underlying mistake is a second effective transfer at `c4` after the first transfer committed and timed out at `c2`.

| Choice | Retained IDs | Evaluations including the original | Interpretation |
| --- | --- | ---: | --- |
| Default signature | `c1 c2 c3 c4 end` | 26 | Same final state and violation evidence. The same-key retry at `c3` and the surrounding reads remain necessary. |
| `--rule duplicate_effect --at c4` | `c2 c4` | 15 | Two commits explain the duplicate. Removing the reads and retry introduces extra violations. |

## Matching semantics

The original must be a valid failed task. A silent but otherwise successful task is excluded. The answer, scenario binding, action IDs, order, arguments, keys and every retained observation remain unchanged. Only complete steps may be removed. If an observation becomes stale, the scorer returns `E_REPLAY` and the trial is rejected. Other input errors stop the operation.

- **Signature mode** preserves answer, state, protocol and task booleans, final state digest and the ordered list of violations. Each call-level violation includes its rule, original call ID, tool, response code, effect flag and cache flag. Episode-level omissions use a null call ID. Counts of neutral reads and cache hits may change.
- **Rule mode** keeps at least one matching witness from the original. `--at ID` pins a specific call and requires `--rule`. A new violation with the same name at a different call or with a different response cannot replace the original witness. Other violations and even the final state may change. An episode omission such as `missing_transfer` can survive in an empty trace.

Both modes compare every candidate with the original predicate. An accepted intermediate result never relaxes that predicate. No user expressions, callbacks, shell commands or model endpoints are accepted.

## Search and budget

For a trace of length *n*, the first block width is *ceil(n / 2)*. Try non-overlapping contiguous blocks left to right, including a shortened tail. Defer one-element tails to the singleton pass. Halve the width with integer division until width one. After each accepted deletion, restart on the shorter trace and clear any earlier singleton checks.

`--budget` accepts 1 through 2048 and defaults to 256. The original evaluation and every trial cost one unit, including invalid replays. There are no uncounted validation replays. A budget of one on a nonempty trace returns the unchanged input with no trials.

| Status | `one_minimal` | Meaning |
| --- | --- | --- |
| `verified` | `true` | Every single deletion from the final nonempty candidate was tried and rejected. |
| `budget_exhausted` | `null` | Another evaluation was required. Treat the saved trace only as the current candidate. |
| `empty` | `null` | There are no remaining calls to test. |

Completing the last required check exactly at the limit still yields `verified`. A 1-minimal candidate can have a shorter alternative elsewhere in the search space. For example, issue four stock transfers with identical arguments and key, distinct IDs `c0` through `c3`, no observations and no reads. With `--rule write_before_read`, the reducer keeps `c2 c3`. Only `c3` still has its original cached response. Removing either call loses that evidence. The different subsequence `c0` alone also preserves an original timeout witness. See the [exhaustive and randomized checks](../tests/test_reduction.py).

## Outputs and errors

`--output` names a **new directory** under an existing parent. The command never overwrites an existing file or reuses an existing directory. It creates two UTF-8 JSON files exclusively. If storage fails during writing, a partial directory may remain. Treat only successful CLI output as a completed bundle.

- `trace.json` can be supplied directly to `score`. Input accepts JSON or a file ending in `.jsonl`.
- `report.json` contains the algorithm version, scenario and oracle hashes, predicate, before/after summaries, budget, evaluation count, status, checked singleton IDs and ordered attempts. Each attempt lists the pre-deletion and trial trace hashes, removed IDs, decision and reason. Valid trials record the final state hash. Signature mismatches list changed fields. Stale observations include the error and trial step. Reconstruct the search by deleting the listed IDs from the current candidate and keeping the change only when `accepted` is true.
- `--json` echoes the report to standard output. Otherwise the command prints a short human-readable comparison. Exit 0 means a bundle was written, including budget-limited results. Exit 2 indicates an error. `E_NO_FAILURE` means the original succeeded, `E_PREDICATE` indicates a missing target or invalid option combination, `E_SCHEMA` covers out-of-range budgets and `E_OUTPUT` covers output collisions or write failures. Existing [input errors](protocol.md#invalid-input) still apply.

A new search on a saved trace creates a fresh baseline. For a larger budget with exactly the original predicate, rerun on the original input using a different output directory.
