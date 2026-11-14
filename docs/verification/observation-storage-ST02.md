# ST02 — Lossless observation codec

**Complete: isolated CPU codec and regression tests. Not connected to database readers/writers, migrated or deployed.** No source observation, reference, manifest, other draft or running service was changed.

Started **14 November 2026 22:55:24 UTC / 19:55:24 BRT**, against clean `edf282d` in `/Users/bruno/projects/dentro-v12-pdf-fallbacks`, branch `codex/v12-pdf-fallbacks`. The 45-minute deadline is **23:40:24 UTC / 20:40:24 BRT**. Final verification below finished before **23:05:02 UTC**, within the limit. The commit containing this receipt is identifiable with `git log -1 -- docs/verification/observation-storage-ST02.md`.

## Implemented boundary

New module: `backend/app/observation_content.py`. It imports only standard-library dataclasses, hashlib, json and re. It performs no database/network/file/model access and is not imported by an existing application path in this card.

| API | Actual behavior |
| --- | --- |
| `storage_policy()` | Returns the ST01 policy ID and an independent descriptor copy. The supported ID remains `41764f4a822216b47f359f4f24916df3de1e475828632178632b37424608f004`. |
| `prepare_observation(raw)` | Accepts original bytes or text; returns immutable `ObservationContent`, or `UnresolvedObservation` retaining the exact input object and a safe reason/code for unsupported or over-budget historical data. Invalid API types raise ValueError. No caller data is rewritten. |
| `reconstruct_observation(content)` | Validates an evaluated inline or referenced descriptor and returns exact original UTF-8 JSON bytes. Typed `StorageCodecError.code` distinguishes unsupported format/policy, budget exceedance, integrity failure and missing blobs. Referenced errors never return a compact template as evidence. |

Named object/array/string/scalar states track exact byte spans; public standard JSON decoding validates token grammar and string escapes. Numeric grammar is validated without coercing values: original numeric spelling survives, including integers beyond Python's default conversion digit limit and exponents beyond floating/Decimal range. This is not a new numeric interpretation or a lossy JSON re-encoding.

Only every threshold-eligible value at the three ST01 paths moves. JSON keys, unknown values, arrays and protected document/decision/source metadata retain their original bytes. Each original string literal is shared by its full domain-separated SHA-256 and exact bytes; independent observation/source authority is not part of this codec. All ordering, offsets, policy, descriptor, template, blob and reconstructed-body identities are checked. Query row order may vary; declared ordinals/offsets may not.

Preparation self-verifies reconstruction. During reconstruction, the final raw checksum/length is verified before walking the reconstructed JSON. Its eligible spans must exactly match the complete manifest, preventing a self-consistent but selective/wrong-path representation. Dataclass representations omit raw bodies to avoid inadvertently copying full text into logs.

## Acceptance evidence

Thirty new tests are in `backend/tests/test_observation_content.py`; they use the unchanged ST01 golden-vector JSON and standard unittest. No internal mocks, new packages, database fixtures or services are used.

| Requirement | Verified cases |
| --- | --- |
| Exact deterministic bytes/hashes | All four ST01 vectors, exact policy/template/slot/blob/snapshot IDs, repeated preparation, key-order/whitespace changes and exact raw reconstruction. |
| Unicode/escaping and grammar | Emoji, accented/CJK text, CRLF formatting/escaped controls, quote/backslash/slash escapes, surrogate pairs, alternate Unicode escaping, nested unknown structures and 30 seeded randomized legal Unicode examples. |
| Correct eligible paths | Exact 4095/4096-byte threshold, document/page/act strings, decoded escaped keys, non-array index lookalikes, empty/null/missing/non-string fields, unknown large fields and marker-looking ordinary data. |
| Protected identities | Document URLs, digests, archive/policy/decision fields, accepted/rejected metadata and independent source fields survive; repeated literal bytes share one blob without changing any of those values. This proves byte preservation, not runtime permission enforcement. |
| Corrupt references fail closed | Missing blob, bad format/codec/policy, altered template/original checksum/length, wrong blob kind/length/body/hash, duplicate/foreign blobs, incomplete manifest, overlapping/out-of-range/relabelled slots, invalid pointer/types and self-consistent non-string blobs. No template fallback. |
| Bounded input/manifest | Exact **32 MiB** valid referenced record succeeds; oversized bytes and multibyte text are preserved as unresolved. Depth 64/value count 1,000,000 succeed; depth 65/value count 1,000,001 fail explicitly. Slot-count, pointer-byte and encoded-manifest budgets are exercised with artificial descriptors. |
| Preserved unresolved input | Duplicate/escape-equivalent duplicate keys, invalid UTF-8/JSON, BOM, unpaired surrogates, actual NUL, non-finite constants and incomplete input return the unchanged original object with a safe reason. |

Review caught a parser-boundary issue before commit: a purported string blob could otherwise send a deeply nested array to the standard decoder. Blob literal quote/kind checks now reject it before decoding; a 5,000-level malicious array fixture verifies a typed integrity error instead of recursion failure. No acceptance/ownership threshold was changed.

## Commands and results

Initial focused command:

```sh
PYTHONPATH=backend python3 -m unittest discover -s backend/tests -p test_observation_content.py -v
```

The initial 24 cases passed. Review additions increased the focused suite to 30. The final combined command includes all codec cases and the existing pure source-normalization/authority-storage regressions:

```sh
PYTHONPATH=backend:backend/tests python3 -m unittest test_observation_content test_source_text test_authority_storage
```

Verbatim final summary (exit 0):

```text
----------------------------------------------------------------------
Ran 37 tests in 13.424s

OK
```

Additional executed standard-library source checks recomputed SHA-256 for all 47 files pinned by ST00, compared the codec's import AST against its four standard-library imports and checked every codec function's span. Verbatim output (exit 0):

```text
PASS: all 47 ST00 source files unchanged
PASS: standard-library-only codec; no function exceeds 40 lines
```

`PYTHONPATH=backend python3 -m py_compile backend/app/observation_content.py` passed. `git diff --check` passed without output. Staged whitespace and three-file scope are checked before commit. There was no process exceeding ten minutes, PostgreSQL operation, restore/COPY retry, service startup or GPU operation.

## Scope and decision review

Only the new codec, its tests and this receipt are included. ST01's contract/vectors and every earlier receipt remain unchanged. Original IDs/run/source references remain in their existing data stores; this phase never opens them. Legacy inline DB compatibility, role/transaction fences, store/load integration and bounded fetches are still ST03–ST10 obligations; passing pure tests is not their completion or a deployment claim. No new API route or browser interface exists.

Strongest simpler alternative: parse a full JSON object and serialize selected values back into a compact record. Rejected because that loses original whitespace, key/number spellings and escape lexemes, breaking the frozen raw-byte hashes and exact rollback. The bounded structural walk retains those bytes and delegates token grammar to the standard decoder.
