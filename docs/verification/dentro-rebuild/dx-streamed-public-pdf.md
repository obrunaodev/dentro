# Bounded official PDF streaming · 2026-11-17

The isolated `handoff-v1` operator runner accepts `--public-pdf-storage`. A dated task already associated with a retained attachment can stream a PDF up to 8 MiB. HTML and unclassified requests keep their 3 MiB response ceiling. The runner reserves each request against the existing 16 MiB invocation budget. A response above the PDF ceiling stays visible as bounded, with an advertised size or an observed lower bound when available. Direct C2 qualification still requires its existing 3 MiB source evidence.

The new path hashes the original PDF in bounded chunks, checks the same envelope required by native extraction, and verifies the public object by a complete signed read. Migration 0069 lets the existing C checkpoint reference that exact body by digest. The body metadata, C receipt, material version, and next frontier commit together under the current source fence. D1 verifies the existing object and records its normal origin. Older PostgreSQL authority bodies and citation references remain available. A completed object left by a failed SQL checkpoint can be reused on retry by digest.

The final pinned CPU client ran the following on isolated PostgreSQL 16, S3 and Poppler in `d4aproof20261117`.

```text
python -m unittest rebuild.evidence.test_handoff_pdf_runtime rebuild.evidence.test_spool -v
Ran 9 tests in 3.419s
OK
```

The 4,195,045-byte synthetic PDF reached a native page checkpoint. The test counted one public body, one C object receipt, zero raw PostgreSQL bodies for that digest, one S3 PUT after the simulated lost acknowledgment, and zero further source requests after the checkpoint. Additional cases verified the 8 MiB plus one hold, a wrong object left intact, rollback before a C checkpoint, revocation during object verification, and timeouts for trickled headers and an HTTP/1.0 response whose socket had detached. The preceding 55-test matrix passed all 47 existing D1, source-metadata, durable-handoff and direct-C2 tests. Its single error was a Poppler version-probe timeout in the earlier synthetic DX case. The final focused run passed that end-to-end path. The local Python compatibility run returned `Ran 35 tests in 0.471s` and `OK`.

The retained EMATER controls still record one acquired 87,512-byte PDF and two transfers that crossed the former 3 MiB limit. The two capped responses did not retain full bytes, exact sizes, or digests. The DX tests did not fetch those two live files or deploy the feature. [Retained source receipt](../../../rebuild/blind/fixtures/emater-handoff/manifest.json)

Raising the PostgreSQL byte limit was the strongest alternative. It would keep writing a second durable copy of every promoted PDF and would couple attachment sizes to the historical authority store.
