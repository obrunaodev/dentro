# F1 private accounts and preferences

The rebuild catalog now includes a PT-BR login and private profile/preferences
form. The existing public synthetic catalog and authenticated machine transfer
routes retain their behavior. This is local candidate functionality, not a
production deployment, legacy-account migration or personalized catalog matcher.

## Private authority and security

App migrations 0007–0010 add accounts, server sessions, a bounded public IBGE
label replica and owner-scoped preference command receipts to VPS PostgreSQL.
No iaia database credential is loaded. Profiles, preferences, password hashes
and session digests do not enter transfer messages or public catalog rows.

Accounts are explicitly provisioned by an operator; there is no signup,
default account, default password or automatic-login endpoint. Passwords need
12–128 characters, at most 512 UTF-8 bytes. Stdlib scrypt uses an independent
16-byte salt, N=32768, r=8, p=3 and a 32-byte result. A two-operation semaphore
bounds password work, outside the event loop and database locks.

Browser sessions are random 256-bit opaque values. Only SHA-256 token digests
are persisted. The `dentro_rebuild_session` cookie is distinct from the legacy
cookie and is HttpOnly, SameSite=Strict, path `/`, with a 12-hour server expiry.
Public mode adds Secure. Login replaces a supplied session for the same owner;
rotation revokes its predecessor atomically. At most five live sessions remain
per account. Logout revokes the current session; “Encerrar todas as minhas
sessões” revokes every owner session, including a stolen copy. Disabled accounts
are denied at every use. Sessions and private mutations serialize on the
account row, checking expiry after lock acquisition.

Mutations require the exact configured browser Origin and application/json;
private mutations additionally require the session's CSRF token. Input is
limited to 40,000 streamed bytes and five seconds. Duplicate JSON keys,
non-JSON numbers, invalid Unicode and malformed bodies fail closed. Private
responses prohibit caching. The browser stores no credential in localStorage.

## Preferences

One complete command replaces display name, profile text (8,000 characters),
scopes, selected territories and career groups. Owner identity always comes
from the session. An expected revision prevents lost updates; an owner/request
UUID and body digest make identical retries return their committed response.
Reusing the same request ID for different content returns a conflict.

Limits are enforced before the transaction: three distinct UFs and three
distinct cities per UF. Each code and parent is checked against sourced C1
geography. A whole replacement and its receipt commit under the account lock,
so concurrent saves cannot accumulate selections beyond those limits.
Federal scope means workplace; state/district scope means jurisdiction;
municipal scope means the selected municipality. These remain separate from
career choices. Municipal judiciary and independent municipal powers cannot
be selected. A municipal-only preference rejects DF and Fernando de Noronha.
In mixed federal/state/municipal preferences, nonmunicipal localities remain
usable for federal/state interests and must never be treated as municipalities
by a future matcher. No cities means no municipal match. F2/E2 own matching.

`careers.json` records the eight overlapping groups in the approved project
plan. TI points to the existing sourced `backend/reference_data/it_research.json`;
this slice copies no role matcher or private legacy state. The geography import
re-runs C1's complete official snapshot validation, retains only UF/locality
IDs, labels, legal classifications and source provenance, and needs no iaia
connection. Raw national source bodies stay out of app PostgreSQL.

## Run and verify

The catalog API needs `APP_MODE=local` and an exact loopback `APP_ORIGIN`, such
as `http://127.0.0.1:18124`, for a local browser. Public mode is the default and
requires an explicit HTTPS `APP_ORIGIN`. `DEV_AUTO_LOGIN` accepts only `false`
or `0`; any enabled or unknown value rejects startup, including in local mode.
The local Compose file sets its existing port/origin explicitly.

With the existing pinned runtime, an explicitly provisioned isolated PG16 and
an operator-trusted saved C1 capture:

```sh
python3 rebuild/accounts/run.py --instance autonomous20261117 \
  --password-file /tmp/dentro-autonomous-20261117-1050/vps/app_password \
  --snapshot /tmp/dentro-c11-ibge-second-20261116.json
```

This applies migrations twice, validates and imports/replays sourced labels,
then runs unit boundaries and actual HTTP/PostgreSQL integration checks. It
creates two uniquely named synthetic test accounts with random passwords held
only in process memory; it does not delete existing data or contact production.
Use `PYTHONPATH=.:rebuild/catalog python -m rebuild.accounts.manage --login NAME
--name DISPLAY_NAME` inside the configured runtime to provision a browser
account through an interactive password prompt. Never put its password in a
command argument or versioned receipt.

The strongest alternative was a signed stateless browser token. It was rejected
because logout and stolen-session revocation require immediate server authority.
A complete JSON preference replacement was chosen over incremental child-row
inserts so one validated, locked write enforces both selection limits.
