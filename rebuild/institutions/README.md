# C1.2 institutional seeds

This iaia-only command imports a bounded, shared institution seed registry into
PostgreSQL 16.
The bootstrap cohort contains **10 institution seeds and one website-owner
candidate**, supported by nine exact official response bodies:

| Evidence | Records |
| --- | --- |
| CNJ court-family directory and native profile pages | TRF6, TJMG, TJDFT |
| SIORG structured organizational record | Presidência da República |
| CNMP MP-family directory | MPMG, MPDFT |
| PBH government organizational directory | Prodabel, SUMOB |
| First-party institutional self-descriptions | Câmara BH, TCE-MG |
| Website branding only | Prefeitura BH site-owner candidate |

Eight entries are directory members; two are first-party self-descriptions.
The Prefeitura logo establishes only the website's stated owner and candidate
institution type.
It does not establish directory membership, legal nature, publisher authority or
source coverage.
Every actual institution seed remains `unqualified_seed`; the branding record is
`site_owner_candidate`.
These values are stored in `dentro_iaia_institution.discovery_status` for future
registry/review work.
They are not operational approval or publication-source verification.
There is no browser interface, API endpoint or VPS consumer in this slice.

## Reviewed data and identity

[seeds.json](seeds.json) holds all specific institution names/URLs, source
providers, proof selectors, reviewed classification evidence and explicit gaps.
The implementation contains no location, banca, contest or career selection.
No answer-key data is an input.
Provider authority is reviewed data with a stated basis; a valid URL or official
domain suffix alone never qualifies a publisher or a reader.

An institution ID is SHA-256 of the provider namespace, a zero separator, and its
native record identity.
CNJ uses numeric WordPress page IDs; SIORG uses its native organizational-unit
URI; Câmara uses a numeric Drupal node ID; TCE's legal-name/CNPJ block identifies
the legal body, not every organizational unit.
CNMP and PBH supply full record target URIs without separate scalar IDs.
Those complete URIs are retained exactly, including CNMP's supplied HTTP links,
which are not fetched or silently replaced with HTTPS equivalents.
The importer does not merge records merely because names, acronyms or domains
match.
A provider-returned full URI can include a root hostname; identity remains the
provider namespace and the complete recorded native value.
Separate paths on one host remain separate records even when names are equal.
A changed URI requires future explicit alias/reconciliation review; this importer
does not guess that the replacement is the same institution.

Selected HTML elements bind each name to its record/native code.
CNJ's directory anchors must also link to the captured native profile and agree
on its name.
An HTML `record_uri` locator may set `canonical_link: true` when the profile
prints its name in a heading and declares its URI in a separate canonical link.
This locator requires one matching heading and one unambiguous canonical link
in the document head. The link must exactly equal the captured HTTPS profile
URI and omit any query or fragment. Directory members still require a separate
captured directory anchor that resolves to that profile and matches its name.
An HTML base element prevents either page from qualifying under this locator.
Raw-HTML proof fragments and structured SIORG values support reviewed
classifications; the importer does not derive legal nature from URLs.
HTML navigation can contain unrelated malformed widgets, but duplicate
attributes on a selected evidence element are rejected.

Government level, power, institution type, autonomy and direct/indirect
administration are independent attributes.
Unproved values are explicitly `unknown`.
MP is not assigned an invented fourth power or unsourced constitutional autonomy.
DF institution names do not imply DF government ownership.
The bootstrap keeps autonomy unknown for every record and leaves administrative
nature unknown where the source does not establish it.

Territorial evidence is separate from employer ownership and from workplaces.
TRF6's `directory_scope` records CNJ's `(MG)` category; it does not assert exclusive
legal competence, headquarters or job workplaces.
Câmara's `institution_statement` records its explicit description as Belo
Horizonte's municipal legislative body.
Other jurisdiction fields are null with `not_asserted`; null never means national
coverage or every workplace.
References use the imported geography authority.
A state court may have evidenced city competence and a DF body may reference a
DF statistical locality without becoming municipal.
A municipal body cannot use DF's UF/statistical locality as a municipality, and
the importer rejects municipal judiciary.

## Capture and import

Apply the append-only iaia migrations 0008–0011 through the existing migration
workflow first; historical migrations are unchanged.
Use only the owner-only iaia application-role password file.

```sh
python3 rebuild/institutions/run.py --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --capture-to /tmp/institutions-first.json
python3 rebuild/institutions/run.py --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --capture-to /tmp/institutions-second.json
```

The host fetches the reviewed public source set before any database connection.
Requests use validated HTTPS names, public DNS addresses pinned to the TLS
connection, normal certificate/hostname verification and no proxies or redirects.
There is one request per source, a ten-second socket timeout, a 150-second capture
deadline, three MiB per response and 24 MiB per capture.
The parent process enforces a 170-second capture timeout.
Unexpected content type/encoding, incomplete declared response length, corrupt
raw hashes, duplicate JSON keys, incomplete HTML envelopes and oversized/deep HTML
are rejected.

The one-off database worker joins only the existing iaia internal network, mounts
only that authority's credential, and uses the existing pinned dependency image.
It has a read-only filesystem, 384 MiB memory cap and 120-second process timeout.
No image, dependency, network, running-service configuration or restart is needed.
There is no SQLite or other database fallback.

`--snapshot /absolute/capture.json` replays a retained capture against the exact
current reviewed registry revision.
A capture made against an earlier registry is rejected; prior registry revisions
remain in PostgreSQL provenance for future explicit historical tooling.
SHA-256 proves byte integrity, not authenticity of an arbitrary operator-supplied
capture file.
The operator controls the checked-in registry and capture artifact.

## Persistence and failure behavior

`dentro_iaia_institution_document` stores exact source bytes once per content
digest.
Snapshots contain only references/response metadata and the reviewed registry;
raw bodies are not copied into entity rows or every capture.
Each successful invocation records its actual per-source retrieval timestamps,
URLs, response validators and hashes in `dentro_iaia_institution_check`.
Changing volatile page bytes can create additional provenance with zero
institution changes.
The SIORG version field is retained in its raw response; retrieval time is not
presented as an authoritative source release time.

TCE currently declares UTF-8 but supplies Windows-1252 bytes.
The reviewed source metadata explicitly selects Windows-1252 decoding while
retaining and hashing the untouched original bytes.

An iaia advisory lock serializes the short write transaction.
Raw documents, snapshot, changed institution rows and the successful check receipt
commit together.
Unchanged rows retain IDs, first/last material snapshots and physical row versions.
A new name updates its existing provider identity.
Material changes from stale/overlapping capture intervals are rejected; an
unchanged older replay cannot rewind facts and may record an observation.
A missing previously imported institution is held for explicit future withdrawal
reconciliation; no deletion or retirement is inferred.
The command currently owns the whole managed bootstrap cohort, comparing every
existing institution ID against the incoming registry.
It safely rejects partial-provider input to this bootstrap. The separate
[C1.3 directory command](DIRECTORIES.md) independently refreshes reviewed source
listings, preserves their membership history and reports absent institution
families without changing this bootstrap cohort.
SQL failures roll back preceding row/provenance writes and the receipt.
Rolled-back identity-sequence increments are normal PostgreSQL behavior.

The strongest alternative was CNPJ-only identity shared across directories.
CNPJ is useful evidence for a legal body, but individual court-directory and
organizational-unit records do not always supply the subject's CNPJ, and a legal
body is not interchangeable with every unit beneath it.
Provider-native keys preserve the available granularity; future cross-directory
legal-identity reconciliation must be explicit.
Complete classification checks stay together before row construction so a record
cannot be partially accepted after only some of its proof/axis checks pass.

## Verification and limits

```sh
python3 -B -m unittest discover -s rebuild/institutions -p 'test_*.py' -v
python3 rebuild/institutions/run.py --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --snapshot /tmp/institutions-second.json --verify
```

The real PostgreSQL suite uses explicitly synthetic changes and rolls them back.
It covers stable rename identity, stale/overlapping cohorts, same-name/same-host
executive/legislative separation, unchanged replay, source withdrawal, duplicate
native IDs, corrupt evidence, removed directory membership, geography references,
DF distinction, ownership versus competence and a late injected SQL failure.
It compares every public table before/after, including unrelated retained fixtures.

This is a bounded bootstrap, not a complete institutional inventory.
See the [C1.3 scoped directory report](DIRECTORIES.md) for federal legislative
examples, the CNJ federal regional roster, and state/municipal family comparisons.
Its bounded listings also do not establish complete national or pilot inventory.
The inspected SIOM route returned a JavaScript shell and direct PBH detail pages
returned 403; accessible government-directory rows are seed evidence only.
No Diário, banca, workplace, reader capability, historical period or verified
coverage assertion is implemented here; C2–C4 own those relationships and checks.
