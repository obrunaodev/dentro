# F1 private account candidate verification · 2026-11-17

Implemented F1.1–F1.3 in the rebuild candidate: operator-provisioned accounts,
PostgreSQL server sessions, private profiles/preferences and a PT-BR browser
form. The parent independently verified the API and browser acceptance below;
this receipt does not close the delivery ledger or claim deployment.

The isolated `autonomous20261117` VPS PG16 instance received app migrations
0007–0010. No iaia database credential, legacy table, GPU service or production
service was used. C1's saved official IBGE capture was fully revalidated and
5598 UF/locality label/provenance rows were imported into the VPS replica.
Snapshot SHA-256: `eaa9969f60563212ab59e822a6a74593c6fa9a5b7a207e915455635207cd39e0`.
The raw capture remains outside app PostgreSQL. Replaying it preserves every
replica row. Reapplying the app migration manifest performs zero changes.

The [actual verification output](f1-private-accounts-tests.txt) records
`Ran 20 tests in 15.959s`, followed by `OK`, for the command below.
It uses the previously approved pinned runtime, read-only
repository mount, only the isolated VPS application credential, 256 MiB memory,
one CPU, an 80-process cap and bounded temporary storage. Two synthetic accounts
receive independent random passwords held only in test-process memory.

```sh
python3 rebuild/accounts/run.py --instance autonomous20261117 \
  --password-file /tmp/dentro-autonomous-20261117-1050/vps/app_password \
  --snapshot /tmp/dentro-c11-ibge-second-20261116.json
```

Tests start actual Uvicorn listeners and use separate stdlib HTTP cookie jars
against real PG16 transactions. They verify private persistence after a fresh
login, owner isolation (including identical idempotency IDs), login, logout,
rotation and old-token rejection, expiry, stolen-session revocation, disabled
account denial, exact three-UF/three-city acceptance and over-limit rejection,
geographic parent checks, legal DF/Fernando de Noronha distinctions, municipal
judiciary denial, malformed/bounded JSON, CSRF and Origin enforcement,
concurrent revision/idempotency races, and absence of plaintext password/session
tokens in stored records. Candidate cookies cannot authorize machine transfer.
Independent review found a malformed non-ASCII CSRF value could reach string
comparison; the corrected boundary requires exactly 64 lowercase hexadecimal
characters. Actual HTTP tests deny malformed headers on preferences, rotation
and both logout operations while preserving the profile and live session.
The parent's independent rerun of the corrected actual HTTP/PG suite returned
`Ran 20 tests in 20.820s`, followed by `OK`; the original author result above
and the linked author output remain unchanged.

Public-mode Uvicorn startup actually rejects enabled/unknown automatic-login
flags. A separate actual public-mode login issues Secure/HttpOnly/SameSite=Strict
cookies; its secure cookie is not sent over the test listener's plain HTTP.
There is no automatic-login endpoint or default `devadmin`/`123456` account.

Frontend verification used the existing locked dependencies and local
Node 24.22.1: TypeScript returned no errors and Vite 8.3.5 returned
`✓ built in 364ms`. Assets were `index-CqvlVCgw.js` (231.79 kB, gzip 72.78 kB)
and `index-HdM6KTqG.css` (3.85 kB, gzip 1.36 kB). No dependency was added or
installed. The parent independently checked the browser at the new isolated
`http://127.0.0.1:18124`: Ana logged in, saved MG/Belo Horizonte/TI and private
profile content, then reloaded and saw those values preserved. After Ana logged
out, Bruno logged in and saw his own blank private profile and preferences.
Only two synthetic browser accounts were explicitly provisioned for this check;
no original service was changed. This verifies the exercised browser path and
account separation in the local candidate, not a production deployment.

The existing transfer wire suite also returned `Ran 3 tests in 0.007s` / `OK`.
The migration manifest suite returned `Ran 2 tests in 0.007s` / `OK` in the
pinned runtime; the host Python lacks psycopg and is not the application runtime.
`git diff --check` returned no errors.

The strongest alternative was a signed stateless browser token; it was rejected
because logout and stolen-session revocation need immediate server authority.
Complete profile replacement under one account lock was chosen over incremental
selection inserts to preserve the geography caps during races. The single React
form keeps related controlled inputs and account lifecycle together; it exceeds
the usual function-size guideline because splitting each field into forwarding
components would add indirection without a separate responsibility.

This slice does not implement catalog matching, account migration, public signup,
private upload/chat/deletion, production rate qualification or deployment.
The existing public catalog remains explicitly synthetic. Mixed preferences
retain nonmunicipal localities for federal/state interests; a later matcher must
respect the persisted sourced classification when evaluating municipal scope.
