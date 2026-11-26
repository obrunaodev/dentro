# Stable official archive and publisher outage verification

On November 26, 2026, the stable preview served original documents, validated page text and cited answers with external publisher access disabled. The browser's primary document link opens Dentro. The secondary source link preserves the publisher URL. [Stable preview](http://localhost:18129)

## Acquisition and integrity

A historical replay examined 327 signed revisions through sequence 598. It finished without resetting the daily worker's cursor. The iaia archive contained 176 physically archived signed document references and 24 acquired organizer attachments. One additional legacy CGU record identifies the proof linking two of those original files. Reading every distinct object through the dedicated read-only storage credential verified 200 SHA-256 digests across 100,200,949 bytes. The acquisition queue had zero pending or held rows at this checkpoint. Discovery and page extraction continue independently.

CGU's historical identifier hashes a combination of evidence. The original Diário HTML and the banca's full PDF each have their own verified URL and SHA-256. The stable API served both files. The Diário HTML was 359,099 bytes and the edital PDF was 761,571 bytes. Signed receipts, recovered official captures and current organizer manifests supplied the backfill. No contest IDs are needed as ingestion inputs.

The historical replay and daily worker write original bytes to iaia's content-addressed public object storage. PostgreSQL keeps the relationships, version history, text and page decisions. This division permits exact downloads and deduplication while keeping large files out of catalog database backups.

## Browser and API evidence

| Case | What was verified |
| --- | --- |
| INB | With FGV blocked in Chromium, the opening and first retificação downloaded with their independently recorded digests. The salary question returned a passage from Annex II. The role-specific query cited page 61 for Analista de Sistemas, 40 hours and R$ 7.221,00. |
| Unimontes Edital 09/2026 | The opening, first retificação and separate consolidated vacancy table each opened in the reader and downloaded with the expected hash. A question about the draw led to the quoted text in the table. |
| Hospital Metropolitano Odilon Behrens | The event worker acquired 24 official attachments. Chromium followed the opening's attachment list to Annex II and downloaded the exact PDF while its extraction was pending. After processing, the reader reported 53 pages and the database had 53 indexed pages. A question about job duties cited pages 1, 7 and 9. All three quoted strings matched the offsets on the archived pages. [HOB Annex II](http://localhost:18129/?edital=819e09a4-89d7-4db9-b69b-3ccbcddddd81/10fe7974c6371c13d03d731cde1476b3225f9140d75d656b70fb517bb7aaaeae&attachment=03f3102ac4e4b04b3e4dfeced31f8489c48763adf42a7180410b3354bfa3632d) |

Chromium blocked external requests and independently attempted to open the publisher to confirm the outage. Both archive API containers had internal networks only and no default route. The live question tests ran in extractive mode. The GPU model was idle for these requests.

The isolated PostgreSQL and HTTP regression run reported `Ran 39 tests in 1.570s` and `OK`. Coverage includes missing literal proof, short or corrupt file transfers, cross-contest access, document replacements and failed publisher rechecks. A transient recheck preserves the previous verified attachment and labels it. Confirmed replacement or withdrawal still fences that version from current answers.

## Deployment

The stable frontend and the signed dossier worker were replaced. Four dedicated containers serve the archive and poll for organizer events and attachments. Every other pre-existing service retained its container identity. The preview briefly returned 502 during the archive API cutover, then passed the browser checks. All 49 current catalog IDs matched across the web cutover.

The release directory on iaia is `/home/iaia/dentro-retained-originals.CRe6Ihpl`. It includes the Compose configurations, rollback commands, service inventories and integrity receipt. The SQL and object-store networks are internal. On a future database recreation, reconnect the iaia database to the configured archive database network. The confirmation covers public documents already admitted by the crawler. Unverified event associations and pages awaiting extraction remain visible as incomplete.
