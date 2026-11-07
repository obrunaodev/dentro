# C06: Institution card reader verification

Starting commit: `bb6e6f6`. The implementation is isolated on `codex/coverage-c06`; no production release, deployment, route activation, GPU work, or changes to the shared checkout were made.

## Evidence and scope

The phase-four receipt records a hash of the official directory response but does not contain its archived bytes, and the corresponding archive object was unavailable in the inspected server archive. The two checked-in public fixtures are fresh captures, not the phase-four bytes:

- [IFMG listing](https://portal.concursos.ifmg.edu.br/edital): `ifmg-2026-official-directory.html`, SHA-256 `462436648ded8f1641a2237e2a398780db6b859eea8083867d01b1a49fc10a08`.
- [IFMG detail](https://portal.concursos.ifmg.edu.br/edital/ver/168): `ifmg-2026-official-contest.html`, SHA-256 `b864e303e0a90dfa46fae50eb82e1e11dd3b4aaa4e4e288d8738861b63be2b94`.

The fixture uses an explicitly approved `/edital` namespace. A narrower approval for `/edital/index/abertos` does not by itself authorize its sibling `/edital/ver/168`; this implementation will not silently widen that boundary. Tests replay the frozen pages and simulate I/O; they are not proof of live production collection. The IFMG listing contains 177 cards, including temporary and student selections. The sampled candidate's detail page displays an opening-document date of 7 October 2026; that display date is preserved as an observation, not asserted as the original publication date. Its listing does not explicitly identify the original publication date, so that field remains unknown.

The generic acquisition derives a scoped, declarative recipe from repeated cards and validates one matching detail page before using the existing record parser. It records separate candidate rows and excludes identifiable internships, temporary teacher selections and scholarship selections with distinct reasons. Generic selection titles are not automatically treated as temporary. A differently named synthetic layout checks multiple links in one card, missing and explicit dates, navigation links and the absence of an IT keyword requirement. The byte-bound HTTP charset is restored when archived listing HTML is replayed.

The sample explicitly remains incomplete: the test does not establish pagination exhaustion, a five-year archive, or complete institution coverage. C07 addresses enumeration and archive proof; C08 addresses gazette-to-institution discovery.

## Detail-inspection limitation

A direct CPU inspection of the sampled detail scope produced `headings: [] links: 24 text_chars: 28337` and `pdf file links: 12`. The existing inspector only accepts `h1`, `h2` or `h3` as its identity heading, whereas the title in this scoped page is not one of those. Therefore the listing candidate can be retained, but this check does not prove downstream identity confirmation, attachment ownership, PDF extraction, or publication of IFMG in the catalog. This is an engineering gap, not an instruction for an administrator to review 177 cards. The ordinary admission fixture stops at admission and does not test the complete detail-processing workflow.

## Design alternative

A whole-page fallback was rejected because navigation and unrelated documents could be mistaken for concurso records. The implemented reader instead requires repeated scoped cards, an explicitly matching publisher, a bounded source namespace and an independently sampled detail page.

## Test results

The wider relevant regression suite ran against SQLite and a disposable PostgreSQL database before the final encoding-replay change:

```text
Ran 192 tests in 163.059s

OK
```

After that change and the additional charset and scholarship assertions, the affected institution acquisition and card-reader suites ran again against SQLite and the disposable PostgreSQL database:

```text
Ran 47 tests in 70.429s

OK
```

The seven direct card-reader unit tests also passed, including a Windows-1252 response whose charset exists only in HTTP evidence. No GPU was used.
