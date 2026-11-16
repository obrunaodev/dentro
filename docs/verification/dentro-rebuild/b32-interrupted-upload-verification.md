# B3.2 interrupted fixture upload · 2026-11-16

**Verified in the retained isolated SeaweedFS candidate.** Sol Low implemented the bounded drill and regression tests; Sol High independently reviewed and reproduced the final entrypoint. Work started at 17:01 UTC and completed within the 45-minute cap. No running service was restarted, reconfigured or deployed.

## What was proved

For this storage-foundation card, ready means complete-object accessibility through authorized S3 GET, HEAD and LIST requests. There is no application database `ready` flag, browser upload interface, owner capability or upload-finalization endpoint in this candidate. The drill's JSON records actual requests and is not a mechanism that controls visibility.

Using owner A's existing scoped credential, a valid signed PUT declares the complete 4096-byte body length and SHA-256, but sends only the first 1024 bytes. The connection remains open while independent authorized requests check visibility. Its write side is then shut down, and the rejection response is read before closing the connection. Three further checks cover the immediate and short settling period after rejection.

| Case | While incomplete and after interruption | Complete retry |
|---|---|---|
| New synthetic key | GET/HEAD 404, GET `NoSuchKey`, authorized LIST 200 without the key | PUT/GET/HEAD 200; exact bytes, size and SHA-256 |
| Replacement of a separate B3.2-owned key | Prior complete 46 bytes remain readable and listed at their original size | Full 4096-byte replacement succeeds and matches its expected hash |

The interrupted requests returned **499 `ClientDisconnected`** on the pinned SeaweedFS 4.54 build. The terminal error alone is not the acceptance evidence: authorized reads and listing establish absence or preservation of the previous complete object. Successful signed retries establish that valid credentials and an existing writable bucket were used.

The intended full-body SHA-256 is `834dff9cb96445e48a46fb28d41b01d62bd86ea6f76730bfcaf2c5f03ccefc89`. A separate full-length wrong-secret PUT returned 403 `SignatureDoesNotMatch` without creating a key. Sending a full body changed after signing returned 400 `XAmzContentSHA256Mismatch`, with the previous complete bytes still intact. Anonymous, owner-B and wrong-secret reads of the completed new fixture returned 403.

No storage fix or extra staging service was needed for the measured single-request behavior. Existing S3 access checks and atomic object visibility passed the real interruption tests.

## Reproduction and regression tests

The [storage instructions](../../../rebuild/storage/README.md) document the normal entrypoint:

```sh
docker compose --env-file /Users/bruno/.config/dentro-b31-storage-20261116/runtime.env \
  -f rebuild/storage/compose.yaml run -T --rm --no-deps --entrypoint python \
  client -B /work/interrupt.py
python3 -B -m unittest discover -s rebuild/storage -p 'test_*.py' -v
```

Each drill creates a unique run UUID and two synthetic keys, then retains two complete 4096-byte objects. It never overwrites a B3.1 key or deletes stored content. Test HTTP connections have five-second timeouts and bounded bodies/responses; post-interruption observations use three finite checks. No worker or background retry loop was added.

The new tests exercise an actual local HTTP server at the I/O boundary. They verify a full signed length/hash declaration with only a strict prefix transmitted; reject authorization failures masquerading as absence; reject partial bytes despite HTTP success; and reject invalid prefix/body bounds. They run alongside the five existing storage regressions. Parent's actual output was:

```text
Ran 9 tests in 2.057s
OK
PASS: both original fixtures retain exact bytes/hash/size and Last-Modified.
PASS: all 52 original container identities, states, start times and restart counts preserved.
```

Sol High independently reran the final normal entrypoint and all nine tests, with `Ran 9 tests in 2.222s` followed by `OK`. Its additional independently written probe declared 131072 bytes and sent only 4096: absence during and after interruption, successful complete retry, and preservation of an earlier complete replacement target all passed. This extends the measured fixture range to 128 KiB, not arbitrary file sizes.

## Evidence and preservation

| Run | Evidence |
|---|---|
| Final developer run `dcc5ae8530c7438f834c9de72a1dc084` | `/tmp/dentro-b32-storage-dcc5ae8530c7438f834c9de72a1dc084.json` |
| Parent rerun `1c12ce2b18364cf499376ed94e1ffc04` | `/tmp/dentro-b32-parent-verification.json` |
| Final independent normal run `4058ffc6c05542ee88b22bc952a7d93f` | `/tmp/dentro-b32-review-final.json` |
| Original container and fixture baseline | `/tmp/dentro-b32-baseline-20261116/` |
| Final read-only object inventory | `/tmp/dentro-b32-final-inventory.json` |

The complete final inventory contains 18 objects totaling 188625 logical bytes, including the two original B3.1 objects and retained developer, parent and reviewer fixtures. It was obtained through authorized untruncated bucket listings. No cleanup occurred. B3.3 must enumerate the actual retained objects, including the independent probe's keys; it must not assume storage still contains only the original two fixtures. This inventory is not a backup or a consistent body/metadata restore checkpoint.

Parent compared both original 81-byte fixtures against the pre-test baseline: exact bytes, SHA-256, size and Last-Modified remained unchanged. All 52 pre-existing containers, including the storage services and completed initializer, kept their original IDs, states, start times and restart counts. No package installation, image pull/build, configuration change, PostgreSQL migration, remote/GPU operation or unrelated draft edit occurred.

An initial parent read-only check could not import `verify` because its overridden client command used the inherited working directory. Adding `PYTHONPATH=/work` corrected that invocation before baseline reads; it made no storage changes. One independent LIST probe similarly corrected query encoding before mutation. Early developer diagnostic prose called the aborted status 400; the actual saved responses and accepted evidence report 499. Earlier bounded diagnostic runs retained their test objects; an overwritten initial diagnostic JSON is not presented as a preserved receipt.

The reviewed manifest SHA-256 is `a185b2ff10d886b59d19c37ba78eeb9a3f6ba9b5dd4518a3a9a6dc9c952cd6b9`, covering `README.md`, `interrupt.py` and `test_interrupt.py` under `rebuild/storage/`. Sort full repository-relative paths and hash UTF-8 lines `<file SHA-256>  <path>\n`.

The strongest alternative was an application staging-and-promotion layer. It remains appropriate to later application validation, quarantine and immutable finalization; it is unnecessary to prove this card's already atomic small single-PUT boundary. No client-side ready flag was substituted for checking real storage visibility.

B3.2 is complete locally. Multipart/large uploads, process or host failure, orphan-chunk reclamation, application authorization/finalization and immutable-write policy remain outside this proof. B3.3 independent restore is still open, so Phase B is not complete.
