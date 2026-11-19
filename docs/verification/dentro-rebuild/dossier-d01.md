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

A per-edital queue would make authorizations, openings and later corrections compete under separate job identities. The canonical contest key and separate evidence generations make those paths converge while retaining earlier inventory provenance.
