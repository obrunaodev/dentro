# C08 continuation: independent directory and IFMG edition

Starting commit: `e82f46c` (`codex/coverage-c08`). The ending commit is the commit containing this receipt.

## Implementation and evidence

The crawler can now queue a bounded, CPU-only issuer lookup using the user's selected states. Its configured independent source is the public CONARQ directory API. The lookup verifies the region index, the complete state-directory frontier, the issuer's legal name and administrative parent, and the HTTPS institution homepage. It keeps the original archived responses and rechecks them before relying on the resulting institution authority.

The actual archived IFMG DOU article contains both the full legal name and the shorter name used on the portal, explicitly connected to the same acronym. The new matcher requires that evidence and rejects conflicting acronym definitions. A verified gazette portal is limited to the single edital proved by its directory, act, listing and detail pages. Other cards on the same portal are not admitted under that permission. A new source route is initialized only if the source has no legacy collection history and its gazette route is already owned by v2.

The integration replay starts with the retained original DOU observation and article. It uses actual archived CONARQ region, state and detail responses, the institution homepage, and the portal root, listing and detail. It verifies Edital 1077/2026, admits the corresponding portal record into the same workspace as the gazette act, and checks that altering the directory archive revokes both issuer and portal authority. The archive URLs in the test are supplied by the captured directory and act, rather than user input. The surrounding user, registry and queue are isolated test fixtures.

CONARQ API captures are in `backend/tests/fixtures/conarq-2026-*.json`. The state directory contained 72 records at capture; its three-page and 100-record-page responses were both tested. The captured portal root is `ifmg-2026-portal-root.html`, SHA-256 `0961b2cec76be0daff28e14dfe7b56f8f5d298d278021eda78f8395d33c2fc9a`; the institution homepage is `ifmg-2026-official-home.html`, SHA-256 `8b9a44ad4c7b5c77b9e7c0eaa5ff6e734639264359d607380d336b9b74f3a200`.

## Limits

This is a replay of retained official evidence, not a live coverage measurement. The independent directory path automatically approves only federal executive issuers whose explicit gazette hierarchy and directory record share the same ministry. CONARQ is not a complete inventory of all federal, state or municipal institutions, and searches are limited to the user's selected states and a bounded number of pages. Missing or incomplete directory evidence remains unresolved.

The registry currently identifies a publisher by URL and scope. Consequently, if a second edital is found at the same already edition-scoped portal URL, it is retained with `different_edition_requires_separate_channel` instead of overwriting the first edital's authority. Supporting multiple separately verified editions at one portal remains engineering work. Existing C10 legacy identity repair remains separate.

No application image was built, deployed or activated. Production data, GPU workloads and the unrelated drafts were not modified. Schema version 42 adds the issuer-directory search table; the discovery policy gains one public directory API configuration.

An alternative was to approve the complete portal host from the gazette link alone. It was rejected because a portal can serve multiple institutions or bancas, so that would authorize unrelated concursos without independent identity and edition evidence.

## Verification

The final isolated SQLite and PostgreSQL portal replay reported:

```text
Ran 4 tests in 44.593s

OK
```

The isolated SQLite and PostgreSQL source-owner, authority and employer regression suite reported:

```text
Ran 73 tests in 101.131s

OK
```

The local directory-evidence and issuer-alias suite, including the pagination boundary check, reported:

```text
Ran 11 tests in 3.990s

OK
```
