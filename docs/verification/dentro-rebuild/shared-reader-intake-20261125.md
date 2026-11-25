# Shared intake and interrupted municipal archive replay

**November 25, 2026.** The test starts at the Maceió municipal homepage, outside the Federal/MG/BH pilot. The public evidence was downloaded from the official sites. The worker interruption, PostgreSQL writes, signed transfers and candidate API reads took place on isolated local services. Production enrollment and catalog data were untouched.

## Discovery and independent check

1. Select Maceió's municipal Executive and search November 2–24 in publisher order. The only starting information is the municipality, branch, dates and official municipal homepage. Follow its Diário link, its search form and the selected Prefeitura entity. The form identifies SIGPub entity 3493. The registry qualifier independently verified a dated result and its original. [Municipality](https://maceio.al.gov.br/) · [Official municipal archive](https://www.diariomunicipal.com.br/maceio/pesquisar?busca_avancada%5Bentidade%5D=3493)
2. No day in that window exceeded five pages. Extend the search to April–October, selecting older days by their number of listing pages before examining their acts. The official search received the entity, date and page. No employer, act number, concurso title or document URL was supplied as a search term. An official September notice identified a March opening by date and number. The original was recovered from that dated Diário. [September notice](https://www.diariomunicipal.com.br/maceio/materia/917706DD) · [March opening](https://www.diariomunicipal.com.br/maceio/materia/302E335F)
3. The native sixth listing page for April 29 advertised a Guarda Civil Municipal retificação. Its operative text refers to the March 4 Edital 001/2026. The amendment was signed April 28 and published April 29. The acceptance check uses the publisher's original ordering. [Sixth listing page](https://www.diariomunicipal.com.br/maceio/pesquisar?busca_avancada%5Bentidade%5D=3493&busca_avancada%5BdataInicio%5D=2026-04-29&busca_avancada%5BdataFim%5D=2026-04-29&busca_avancada%5Bpagina%5D=6) · [Original amendment](https://www.diariomunicipal.com.br/maceio/materia/BFAF116F)

| Official day | Listing pages | Original articles | Leads screened | Acts admitted in this exercise |
| --- | ---: | ---: | ---: | --- |
| March 4 | 4 | 81 | 13 | Edital 001/2026, opening |
| April 29 | 9 | 203 | 25 | Retificação of that edital |

The opening HTML hashed to `789a2cd39cc28efde85961c68de7e817289718413e6e73575f65804c023e5862`. The amendment HTML hashed to `b00c5c5312d2c682c785973731dfd336811271092c1ebfb3629f8f51e38bb3a7`. The isolated transport served the original response bodies after checking their recorded SHA-256 hashes. All listing and article bodies from both days were provided. The reader had to derive the eligible acts from those pages itself. The date slices used in the isolated scheduler were selected from the blind discovery. This was a historical replay, not a live unattended crawl of the entire four-year window.

## What the worker and candidate API proved

- The ordinary daily worker reserved the municipal reader in PostgreSQL. The test advanced its isolated due date between the two historical issue days. It killed the worker process just before transport returned page six. PostgreSQL contained durable receipts for pages 1–5 and zero finished April day checkpoints.
- The replacement worker used the same database and content directory. It started its listing requests at page six, acquired pages 6–9 and finished with 203 original articles and no acquisition gaps. An unchanged completed range replay made zero further listing requests.
- The crashed worker exited with code 75 at the transport boundary. The second worker waited for the original five-minute lease to expire naturally. The test did not edit the cursor, clear the lease or shorten the retry interval.
- The ordinary intake worker published the opening as revision 1 and attached the amendment as revision 2. Both signed messages were delivered twice over HTTP. The sender verified the receiver signatures. Replayed messages returned the same acknowledgments. The authenticated candidate endpoint `GET /api/catalog/concursos` returned one contest at revision 2. Its stored timeline contained the opening and amendment once each.
- Of the 38 screened leads, 36 stayed held with reasons. A held screening lead is not an independently established missed concurso. The verification establishes the result for the two acts above, not complete municipal or national recall. The concurso lifecycle returned by the historical replay was `edital_published`; this exercise does not establish whether inscrições are open today.

The intake-to-acknowledgment join on the fresh isolated database returned the following records. The contest ID belongs to this test database.

| Source day | Catalog sequence | Contest ID | Revision | Signed acknowledgment saved |
| --- | ---: | --- | ---: | --- |
| 2026-03-04 | 1 | `096eb843-63c0-4a92-a390-6acacddb6b37` | 1 | Yes |
| 2026-04-29 | 2 | `096eb843-63c0-4a92-a390-6acacddb6b37` | 2 | Yes |

An independent observation of the same two captures also ran through intake. It allocated zero additional signed messages. For repeatable CI coverage, the [interruption tests](../../../rebuild/listings/test_range_frontier.py) exercise process interruption, request limits and original-acquisition retries. The [signed catalog test](../../../rebuild/catalog/test_reader_catalog_delivery.py) uses a synthetic sixth-page opening, a real HTTP receiver and two isolated PostgreSQL authorities.

## Implementation boundary

All enrolled date-range readers now use the same PostgreSQL intake queue for ordinary publication leads. Each queue entry points to its original checkpoint evidence. The original and its publisher qualification are verified before publication, with the enrollment rechecked immediately before the signed revision is committed. The queue records the outbox sequence; that identifies the contest, revision and receiver acknowledgment. Existing typed verifiers retain their original queue offsets. Verified directory descendants can enqueue screened leads with parent evidence. A missing original verifier leaves a recorded hold.

The new municipal verifier covers SIGPub, AMM-MT and qualified municipal HTML archives, for the supported forms of permanent openings, amendments and convocations. A page keyword or attachment title is sufficient for screening only. Extending verified publication to another original format still requires a source parser and evidence tests. The new persistent page-resume behavior applies to SIGPub.

Deployment requires iaia migrations 0161 and 0162 before updating the date reader and intake worker. Both migrations were applied on PostgreSQL 16, and a second migration pass applied zero changes. Resumption requires the workers to see the same durable evidence directory across restarts. The stable preview continued to answer its health endpoint with HTTP 200 during this verification; this change was not deployed there.

The alternative considered was increasing the five-page limit or adding a Maceió-specific handoff. A persistent page cursor preserves the request budget across crashes, and one enrollment-backed intake path also serves other municipalities. Maceió identifiers and the benchmark act URLs are confined to verification evidence.
