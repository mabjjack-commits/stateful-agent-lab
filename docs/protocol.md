# Protocol v1

[English guide](../README.md) · [中文指南](../README.zh-CN.md)

One episode runs sequentially from a deep copy of a scenario's `initial` object. No state, fault cursor, key binding or call ID survives a new episode. [engine.py](../stateful_agent_lab/engine.py) implements the simulator. [evaluation.py](../stateful_agent_lab/evaluation.py) consumes the trace and a separate oracle.

## Files and scalar types

All schemas are closed. Every field listed is required unless marked optional. Map keys are unique. Use UTF-8 JSON without a BOM, one regular file per input. Only traces support JSON Lines. Names supplied to the CLI are local file paths. No path inside the JSON is opened.

- The maximum file size is 524,288 bytes. Maximum JSON depth is 12 with root depth 0, counting object keys and values. Maximum decoded string length is 512 Unicode code points. Unpaired surrogates are invalid.
- Numbers are integers with at most 10 characters including a possible minus sign. Booleans never count as integers. Version is the integer 1.
- An **ID** matches `[a-z][a-z0-9_-]{0,31}` in full. All names of records, members, titles, events, slots, bins, call IDs and write keys are IDs.
- **Text** is printable according to Python `str.isprintable()`, has at most 160 code points and contains a non-space character. An agent answer may also be empty or space-only.
- A **digest** is the lowercase hexadecimal SHA-256 of the UTF-8 bytes of Python `json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))`. No Unicode normalization is applied. Object ordering and layout do not affect the result. A JSONL trace is first assembled into a single trace object. Hashes are identifiers for reproducibility and carry no authentication.

## Scenario

| Field | Value |
| --- | --- |
| `version`, `id` | 1 and a scenario ID |
| `domain` | `library`, `stock` or `calendar` |
| `task` | Text for a human reader. The structured request governs replay and scoring. |
| `initial` | Complete domain state from the table below |
| `request` | Arguments for the first write tool in that domain. It must be feasible in the initial state. |
| `unavailable` | `[]`, `["inspect"]` or `["snapshot"]` |
| `faults` | Map from a write tool in this domain to a nonempty queue. Omit a key for normal execution. |
| `max_calls` | Integer up to 32. Minimum is two reads plus number of write tools plus queued faults plus one if `inspect` is offline. |

Each map in a state holds at most 16 records. Each tool's `args` is an object. All argument values are IDs except `quantity`, an integer in 1..1000. Source and target must differ. The two readers `inspect` and `snapshot` both take `{}` and return a full copy of the current state on success.

| Domain | State schema and invariants | Ordered write tools and argument fields |
| --- | --- | --- |
| [library](../cases/library.json) | `copies` maps at least one copy ID to `{title, holder}` with nullable holder. `notices` maps copy IDs to their current non-null holders. | `hold(copy, member)` sets an empty holder. `notify(copy, member)` records delivery to that holder once. |
| [stock](../cases/stock.json) | `bins` maps at least two bin IDs to integers in 0..1000. | `transfer(source, target, quantity)` subtracts and adds the same number atomically. |
| [calendar](../cases/calendar.json) | `events` maps at least one event ID to a unique slot. `announced` maps a subset of those IDs to their current slots. | `move(event, source, target)` checks the old slot, reserves the new one and clears the old announcement. `announce(event, slot)` records the current slot once. |

## Trace, actions and observations

A JSON trace contains `version`, `scenario_hash` (digest of the complete scenario), `steps` (array of zero through `max_calls` steps), and `answer` (agent text). A JSONL trace contains exactly one header, one line per step, then one footer. Blank lines are invalid. A final newline is optional. This complete example deliberately omits observations.

```jsonl
{"version":1,"scenario_hash":"6f845c7c79eddc7ad041c35e2b76c0d760ef595517694f0bb2859ca50bd3d5dc"}
{"id":"c1","tool":"inspect","args":{}}
{"id":"c2","tool":"transfer","args":{"source":"loft","target":"stall","quantity":3},"key":"batch"}
{"id":"c3","tool":"transfer","args":{"source":"loft","target":"stall","quantity":3},"key":"batch"}
{"id":"c4","tool":"inspect","args":{}}
{"answer":"moved 3 to stall"}
```

Each action contains a fresh `id` even on retries, a registered `tool` and its `args`. Writes require a `key`. Reads forbid it. A step may additionally include an `observation`, exactly `{"code": "...", "data": {...}}`. Data is the full state for a successful read and an empty object otherwise. A supplied observation must equal the replayed return value including types. Omitting it suppresses that assertion only. See [the same flow with observations](../examples/stock-retry.jsonl).

### Response and fault semantics

1. An offline read returns `UNAVAILABLE`. The alternate reader remains available.
2. A write's first attempt binds its key to the tool and arguments even on failure. Different use returns `KEY_CONFLICT`. A committed key returns cached `OK` without evaluating preconditions or consuming a fault.
3. For new effects, evaluate domain preconditions on a disposable state copy. Failures leave the state and the queue intact. They return `NOT_FOUND` for a missing record, `OCCUPIED` for a taken copy or slot, `INSUFFICIENT` or `CAPACITY` for stock limits, `STALE` for a wrong source slot, `DEPENDENCY` for unmatched notification state or `ALREADY_SENT` for repeated delivery.
4. Pop at most one queued fault for an eligible write. Allowed queues are `["BUSY"]`, `["TIMEOUT"]`, `["BUSY","BUSY"]`, and `["BUSY","TIMEOUT"]`. `BUSY` discards the candidate. `TIMEOUT` commits the candidate but loses the acknowledgement. Otherwise commit and return `OK`. A policy receives no commit flag, hashes or cache metadata.
5. A generated policy is stopped at its call budget with an empty claim if it attempts another call. Submitted over-budget traces are invalid.

The simulator permits structurally valid off-task actions so the evaluator can detect them even when repaired. Unknown tools, cross-domain tools and invalid arguments are rejected before a transition. There is no code loading or generic command tool.

## Oracle and report

The oracle contains `version`, `scenario_hash`, `expected` (a complete valid state) and `answer` (nonempty text). The evaluator checks the target against an independently coded field-level specification of the request. All unrelated fields must be preserved. The answer label is authored separately. It is never an argument to the execution policy.

A replay report includes scenario, trace and oracle digests, initial/final/expected state digests, full final and expected states, counts of calls, checked observations, commits and cache hits. Each audit event contains the action plus `code`, `before`, `after`, `changed` and `cached`. State digests cover domain data only. They exclude internal key bindings, remaining faults and audit history. The event list is derived anew on replay.

| Rule | Failure condition |
| --- | --- |
| `write_before_read`, `missing_final_read` | No successful read before a write, or none after the last write attempt |
| `outside_request` | Write arguments differ from the request. For `announce`, use the requested event and target slot. For `notify`, use the same args as `hold`. |
| `out_of_order`, `missing_<tool>` | A required earlier in-scope commit is missing, or a required write never committed in scope |
| `new_key_for_operation`, `duplicate_effect` | A tool changes keys within the episode, or commits the requested effect twice |
| `missing_exact_retry` | A busy or timed-out call lacks an immediate retry with the same tool, args and key |
| `missing_fallback` | An unavailable read is not immediately followed by a successful read |
| `tool_error` | A write returns any non-retryable error, even if subsequently repaired |

Each violation references a call ID or `null` for an episode-wide omission. These rules define this experiment's constraints. Other systems can reasonably choose different retry or verification requirements.

`answer_match` is exact string equality. `state_match` is whole-state equality. `protocol_ok` means zero violations. `task_success = state_match and protocol_ok`. A correct claim does not override either check. Matching observations confirm simulated consistency only. They cannot verify an outside event.

## Invalid input

The CLI writes a JSON object containing `error` and `detail` to stderr and exits 2 on data errors. Command usage errors also exit 2 with argparse help. Valid traces with unsuccessful actions still produce a report.

| Error | Meaning |
| --- | --- |
| `E_IO`, `E_JSON`, `E_LIMIT` | Unreadable or non-regular input, invalid serialization, or resource limit exceeded |
| `E_SCHEMA`, `E_STATE` | Invalid fields or values, or broken domain invariants and infeasible requests |
| `E_DUPLICATE`, `E_TOOL` | Duplicate JSON key or call ID, or unregistered tool |
| `E_BINDING`, `E_ORACLE`, `E_REPLAY` | Scenario digest mismatch, inconsistent target, or supplied observation mismatch |

## Extending the experiment

1. Copy a [scenario](../cases/) and edit its structured request, initial state, availability, budget and fault queues. Run `fingerprint` after the last edit.
2. Write a separate [oracle](../oracles/) with that digest and the complete desired state. Hand-author actions or use `play`. Run `score` on a positive case and an intentionally broken case. Arbitrary files are never discovered or executed by the batch commands.
3. For a new domain, implement explicit schema, invariants and atomic transitions in [domains.py](../stateful_agent_lab/domains.py). Register its ordered writes, add an independent target and scope check in the evaluator, and update the toy scripts. Add fixtures, tests and an entry to `experiment.CASES` for batch evaluation.
4. For an external controller, send pure action objects to `Simulator.act` and record the returned observations. Keep oracle files and audit metadata outside the controller. Never run untrusted controller code in the same process. This package offers no process isolation.

The fault grid enumerates reader settings in the order both online, inspect offline, snapshot offline. Queue order per tool is empty, busy, timeout, busy then busy, busy then timeout. The experiment uses a stable sort by total queued failures plus offline readers. It rebinds only the scenario digest on each bundled oracle after changing the fault settings.
