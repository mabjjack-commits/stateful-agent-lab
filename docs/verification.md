# Verify a reduction handoff

[English guide](../README.md) · [中文指南](../README.zh-CN.md) · [Reducer](reduction.md)

A received trace may still produce a duplicate transfer after someone has rewritten a call. A successful replay of that trace alone cannot tell you whether it came from the original by deletion. `verify-reduction` takes the **scenario, oracle, original trace, candidate trace and report**, in that order, and checks the relationship. No destination directory is needed. It reads the five explicit local files, writes the verdict to standard output and never follows paths supplied inside the JSON.

## Try the supplied handoffs

**Keep the recipient's settings unambiguous.** A wrapper combining fixed and optional command arguments must supply each switch, rule, call ID and budget at most once. For example, `--budget 4 --budget=33` exits 2 before any replay, even if both values are individually valid. This also applies to identical repetitions, both argument orders, `reduce --output` and `play --policy`. Long option abbreviations are disabled. One `--rule` and one `--at` may be used together. A usage error writes diagnostics to stderr, leaves stdout empty and creates no output directory.

Run these from the project root. The checked-in examples come from the same fictional stockroom as the [nine-step input](../examples/reduction/stock-noisy.jsonl).

```sh
bundle=examples/verification
python3 -B -S -m stateful_agent_lab verify-reduction cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl "$bundle/candidate.json" "$bundle/report.json" --json
```

Substitute the last two filenames to try the other examples. Each row is an expected result, including the intentional failures.

| Candidate | Report | Extra option | Exit | Expected finding |
| --- | --- | --- | ---: | --- |
| [candidate](../examples/verification/candidate.json) | [report](../examples/verification/report.json) | none | 0 | Five calls preserve the original signature. Every singleton deletion is rejected. |
| candidate | [forged-signature](../examples/verification/forged-signature.json) | none | 1 | The claimed final state match disagrees with the simulator. |
| [edited-call](../examples/verification/edited-call.json) | report | none | 1 | An altered write key gives the same failure but fails the deletion check. |
| [partial](../examples/verification/partial.json) | [false-minimal](../examples/verification/false-minimal.json) | none | 1 | Deleting `start` still reproduces the failure. |
| partial | [cutoff](../examples/verification/cutoff.json) | none | 0 | The original search stopped after seven evaluations. No minimality claim was made. |
| candidate | report | `--budget 4` | 3 | The verifier can check only two of five deletions after the initial replays. |
| candidate | report | `--budget 32` | 3 | All five deletions fit but the complete 26-evaluation audit does not. |

For a rule-focused handoff, specify the intended rule and call selection **independently**. Use exactly the same matching options as the agreed reduction. For example, after generating a bundle with the [focused example](reduction.md#example),

```sh
python3 -B -S -m stateful_agent_lab verify-reduction cases/stock.json oracles/stock.json examples/reduction/stock-noisy.jsonl "$work/focus/trace.json" "$work/focus/report.json" --rule duplicate_effect --at c4
```

The verifier defaults to the complete signature. A rule-only report cannot switch it into a weaker mode. Without `--at`, any original witness for that rule qualifies. Other violations and the final state may change in rule mode. If an ID was agreed upon, supplying that ID protects against accepting a different occurrence.

## What the verdict covers

1. Replay the original and candidate separately with the same [protocol](protocol.md) and oracle. The original must fail. Confirm the same answer and exact in-order subsequence of parsed steps, including call IDs, tools, arguments, keys and optional observation fields. JSON and JSONL can be mixed. Formatting and object key order do not matter.
2. Independently compare simulated final states, all four outcomes and ordered violation evidence for signature mode. Rule mode checks the selected original evidence, including response code, commit and cache flags for call-level violations. Verify the reported summaries, hashes, predicate, budget accounting and claimed status against the inputs.
3. For a claimed 1-minimal candidate, try each single deletion from that candidate afresh, without reading the reducer's decisions to determine which calls to try. A stale observation invalidates a deletion. Stop at the first valid counterexample and report its ID. A complete pass establishes only that no **single** deletion works under the selected condition. See [a shorter alternative](reduction.md#search-and-budget).
4. Reproduce the deterministic `block-delete-v1` search and compare the candidate and entire report, including ordered attempts, accepted flags, hashes and explanations. This step shares the production search implementation. The deletion and failure checks above use their own comparisons. An alternative valid reduction produced by a different search can fail this exact audit.

The verifier accepts `--budget` from 2 to 2082, default 2082. This is separate from the reported reduction budget. Count two initial replays, up to 32 fresh singleton checks, then up to 2048 evaluations to reconstruct the audit. No audit starts if its reported cost exceeds the remaining allowance. A dishonest estimate cannot exceed the verifier cap. The normal [file and JSON limits](protocol.md#files-and-scalar-types) apply to every input, including the report.

| Exit | Verdict | Meaning |
| ---: | --- | --- |
| 0 | `consistent` | The failure, deletion and complete report agree. Read `one_minimal` separately. An empty trace or honest reduction cutoff has a null claim. |
| 1 | `invalid` | A contradiction was found. Look at `reason` and, if present, `removable_id`. |
| 2 | input error | Invalid CLI usage, unreadable file, malformed input, invalid original or unsupported schema. |
| 3 | `unverified` | The verification budget could not cover the checks. Increase it before accepting the handoff. |

Use `--json` for structured output. Require `status == "consistent"` and `one_minimal == true` if your consumer requires a verified local minimum. A true `failure_preserved` by itself is insufficient. The read-only verifier authenticates neither the sender nor the provenance of the supplied inputs. Compare against a trusted original, scenario and oracle. A coherent set of fabricated files can still be internally consistent. Results apply only to this deterministic simulator and cannot prove real-world actions or model behavior.
