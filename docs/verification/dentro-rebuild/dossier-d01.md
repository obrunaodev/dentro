# D01 · Canonical dossier enrollment

The isolated PostgreSQL candidate at `8e60e6e` applied five additive migrations through 0137. Repeating the migration returned zero applied. The release has one dossier queue row per canonical concurso, bounded claims, generation-bound writes, and independent cursors for historical sources. The earlier candidate queue and its stored origins are retained.

| Verification | Result |
|---|---|
| Migrate and replay | `PASS: iaia migrations applied=5 total=137` and `PASS: iaia migrations applied=0 total=137` |
| Focused PostgreSQL regressions | `Ran 30 tests in 0.394s` and `OK` |
| HOB real signed act | Restored exact source snapshot and delivery envelope in a rollback-only QA transaction. Two replays produced one claim for the original contest, revision 1, generation 1. |
| CGU real signed act | Same procedure. Two replays produced one claim for the original contest, revision 2, generation 1. |
| Authorization-to-edital transition and full-edital enrollment | Exercised using isolated fixtures, including stale leases, claim exhaustion and preservation of the last successful inventory across a failed correction. |

The exact replay used read-only exports from the live authority. The sample UUIDs were supplied in the verification harness. Production replay discovers committed rows. The named-case replay exercises signed act enrollment. It does not exercise a live legacy full-edital recovery or organizer acquisition.

## Historical CLI replay

A read-only PostgreSQL dump from the stable iaia authority was restored to a separate QA PostgreSQL instance with the original approval rows and their foreign keys. The candidate CLI applied the dossier migrations, then discovered committed history without contest IDs or source positions as input.

```text
PASS: iaia migrations applied=10 total=137
PASS: iaia migrations applied=0 total=137
```

First run of `python -m rebuild.listings.contest_dossier --enroll-history 100` and its rerun:

```json
{"act": {"examined": 40, "eligible": 40}, "edition": {"examined": 4, "eligible": 4}, "legacy": {"examined": 1, "eligible": 1}, "prior": {"examined": 0, "eligible": 0}}
{"act": {"examined": 0, "eligible": 0}, "edition": {"examined": 0, "eligible": 0}, "legacy": {"examined": 0, "eligible": 0}, "prior": {"examined": 0, "eligible": 0}}
```

The replay produced 38 canonical queue rows. All four signed full-edital approvals matched their exact intake candidate and outbox contest at sequences 4, 5, 6 and 77. The CGU recovery joined the acknowledged reference at sequence 2, with immutable proof SHA-256 `8ffc2e3994aa17ca112db1d5815302a812b547cd885a63ae8bac682445b9ee99`. Its queue row combines act revision 2 and legacy candidate `af230e95c2ea58eed460a5b91f0e8b69e7c78797b91ba3bf83c5d22cfe5bf7f7` under contest `ecab1be6-4e77-47ee-b415-adb2e423ce93` at generation 2, with edition digest `29d1cd676a8915877ae288796228a6a3c84a12748a08f4a34bb4370af8677d77`. HOB retained contest `819e09a4-89d7-4db9-b69b-3ccbcddddd81` at act revision 1 and generation 1, with an empty edition candidate. A further no-op replay preserved the complete queue fingerprint `2b965b12213b9428d6e86d1bb48f8d8b`, including both generations.

The CGU reference had zero withdrawals and zero newer revisions in the restored snapshot. Organizer acquisition is outside this verification.

A per-edital queue would make authorizations, openings and later corrections compete under separate job identities. The canonical contest key and separate evidence generations make those paths converge while retaining earlier inventory provenance.
