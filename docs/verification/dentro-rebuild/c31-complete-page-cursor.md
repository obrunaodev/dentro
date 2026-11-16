# C3.1 complete-page cursor — author verification

Implemented locally in `rebuild/listings` with additive iaia migrations 0023–0025; no deployment or independent review is claimed. C3.2 overlapping dates and C3.3 route aliases remain outside this card.

The [module guide](../../../rebuild/listings/README.md) describes identity, bounds, protocol support and unresolved behavior. Tests use actual isolated PostgreSQL 16 app connections and mocks only at the source-fetch boundary. The supported real DOM protocol is the retained public date-lookup response already evidenced by C2.2; this card does not claim live discovery coverage or server-side pagination.

Commands and observed output:

```text
python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password
PASS: iaia migrations applied=3 total=25

sh rebuild/listings/check.sh
Ran 7 tests in 0.345s
OK

sh rebuild/listings/replay.sh --max-pages 1
{"scan_id": "20f829066fe0150338d4007c6424a3946495df0ea2d2f7247673e0a9c85ed707", "next_page": 1, "terminal": false, "pages": [{"page": 0, "items": 2, "replayed": false, "terminal": false}]}

sh rebuild/listings/replay.sh
{"scan_id": "20f829066fe0150338d4007c6424a3946495df0ea2d2f7247673e0a9c85ed707", "next_page": 3, "terminal": true, "pages": [{"page": 1, "items": 1, "replayed": false, "terminal": false}, {"page": 2, "items": 0, "replayed": false, "terminal": true}]}

sh rebuild/listings/replay.sh
{"scan_id": "20f829066fe0150338d4007c6424a3946495df0ea2d2f7247673e0a9c85ed707", "next_page": 3, "terminal": true, "pages": []}

python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password
PASS: iaia migrations applied=0 total=25
```

The interrupted-run test commits page 0, fails the page 1 fetch, resumes through a new connection and checks exact fetched page sequence `[0,1,1,2]`. It compares retained page hashes and item counts `2,1,0`, plus the ordered identities and hash of all three item payloads. Exact page replay after terminal completion adds nothing. A late duplicate item triggers a real PostgreSQL unique violation and rolls back the earlier inserted item and page while retaining the previous cursor. Two simultaneous independent app connections read page 0 and race different responses: one commits and the other raises `StalePage`. A request for a missing page 1 predecessor cannot commit page 2. Separate sources and explicit input revisions retain independent cursors.

Protocol regressions reject malformed and duplicate-key JSON, partial pages, duplicate identities, an invalid later item, incorrect DOM dates, missing data and unsuccessful responses. A valid empty bounded DOM date and an explicit fixture terminal empty page remain distinguishable from failure. Source fetchers are called only with the connection idle; no network work runs under the page lock.

Existing source rows and source evidence files are preserved. Only new scan/page/item tables and one named synthetic CLI fixture are retained; test cleanup targets only generated test scan identities. No services were started, stopped or restarted, and no GPU, SSH or legacy backend draft was touched. No dependencies were added.

Strongest alternative considered: worker leases and lease-generation tokens. Short cursor-row serialization provides the needed commit fence without acquiring leases during network work; leases are left to the later extraction card.

The existing migration verifier also passed against the retained candidate:

```text
python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --verify
PASS: iaia migrations applied=0 total=25
PASS: iaia migrations applied=0 total=25
PASS: all existing public fixture and private-reference rows unchanged
PASS: failed pending batch rolls back prior DDL and ledger inserts
PASS: changed applied checksum rejected
PASS: changed applied filename rejected
PASS: missing pending version rejected
PASS: explicit transaction control rejected
PASS: multiple-statement transaction escape rejected by PostgreSQL
PASS: two concurrent migration callers wait and serialize without ledger changes
PASS: missing PostgreSQL DSN fails without database fallback
PASS: iaia retained row snapshot SHA-256 bebf0fcb00db4c874bdf31222b27130052de162896e6b15744f1db4eccf6504d
```

`git diff --check` returned exit 0 with no output.
