# Official date-range acquisition

Run the date-range command with the isolated iaia PostgreSQL 16 application role after applying migrations. It accepts reviewed official roots and inclusive publication dates. The root registry supplies each source's authority and scope. The reader profiles describe expected protocol families and permitted hosts. DOU and DOM discover their current browser routes from official pages. The MG reader verifies its public app bundle before using reviewed reader paths. New institutions can be enrolled through the root registry without adding concurso names or document URLs to the collector.

```sh
python -B -m rebuild.listings.date_range \
  --roots /inputs/roots.json --start 2026-11-09 --end 2026-11-15 \
  --observation pilot-live --work /evidence --max-tasks 40 --seconds 780
```

Use the same roots, profile, observation name and dates to resume from PostgreSQL. Each official gazette date checkpoints separately. Geographic and institution roots get one bounded traversal for the requested window. A source-aware parser must establish an exact-date empty listing before the collector uses `empty`. `checked` refers to a completed supported reader or registry response. `partial` retains usable records with missing coverage. `blocked` identifies a checkpoint that could not establish date-range coverage and includes the observed cause. Institutional archives retain explicit coverage gaps while their reader is unqualified. Coverage of the supported publisher dates is separate from coverage of every institution or concurso.

The default command resumes without replacing finished checkpoints. An explicit `--retry-gaps` grants one further attempt per incomplete root checkpoint. Each attempt retains its own PostgreSQL receipt. When a retry is blocked after a partial success, the export `checkpoints.jsonl` keeps the earlier partial evidence and the command reports the failed retry separately with its digest. `bodies/` stores public response bytes and decoded page text by SHA-256. MG signed envelopes retain their original bytes. PDF analysis verifies the encapsulated content, extracts its text with Poppler, and records the source response and text digests. The retained lead counts measure publications and pages. Concurso identity, eligibility and IT preferences are downstream decisions.

The reader uses TLS hostname verification and approved source-host boundaries. Optional `--tls-issuers /inputs/issuers.json` supplies a verified missing intermediate only for a configured source. For each hostname the JSON records the adjacent `.der` file name and reviewed SHA-256. The certificate must chain to the worker's normal trust store. The anonymous MG public session is used at its approved origin, and its token is excluded from evidence.

The DOU reader can reach the date interface through the publisher's linked iframe when standard navigation fails. A Section 3 timeout gets one immediate 45-second canonical retry. Remaining attempts can use the linked reader alternate. All attempts use the same date and section checks and stay inside the source-day deadline. Use `--retry-gaps --retry-root federal-publication-discovery` to retry incomplete federal checkpoints without rechecking the other sources in the run.

To retain PDFs for up to eight publication IDs already found in a regular Section 3 listing, select the IDs from the completed observation and run:

```sh
python -B -m rebuild.listings.range_dou_pages --run-id "$RUN" --day "$DAY" \
  --bodies /evidence/bodies --output /new-page-evidence \
  --publication "$OBSERVED_ID"
```

The command reads the current PostgreSQL checkpoint, rehashes and reparses the original listing, and derives the official viewer URL from its printed-page locator. The PDF must reproduce the edition number, date, section and page authentication code. Each distinct printed page is downloaded once. The export includes title correspondence, original page bytes and native text by digest. Other sections, extra editions, missing pages and failed PDF checks stay explicit. The receipt has `fact_approval=false`. Review, D1 promotion, extraction scheduling and catalog admission still require their respective proof paths.

Institution profiles can enroll a directory, an archive, or both. Directory receipts record membership and its exact page digest. A member still needs its own verified publication channel before Dentro can claim archive coverage. Calendars prove the daily document inventory separately from PDF extraction. The calendar protocols accept windows of up to 31 days per run. Public indexes such as TJMG's retain verified edition dates even when the signed PDFs require CAPTCHA. A dated link caption stays a lead until the publisher confirms the identity.

To check agency routes from a completed directory observation, use its run ID and exact retained body folder.

```sh
python -B -m rebuild.listings.range_members --roots /inputs/roots.json \
  --directory-root mg-executive --roster-run "$ROSTER_RUN" --roster-work /evidence/rosters \
  --start 2026-11-02 --end 2026-11-08 --work /evidence/members --seconds 780
```

Each member gets a separate PostgreSQL checkpoint. The worker re-reads the directory rows from the official body before building its plan. It follows an official site link from the directory's designated field and keeps shared portal paths scoped to that member. An archive heading qualifies a candidate route. The member still has a date-window gap until its publication inventory can be proved. `--retry-transient` retries one blocked attempt for a temporary failure and preserves the original receipt. The offline `range_member_receipt.py` evaluator reconstructs the configured rosters and verifies that every member has an outcome.

### Publisher routes from current checkpoints

Nightly MG observations pair the `mg-executive` directory and `mg-publication` gazette checkpoints for the previous civil day. The Diário do Executivo route applies only to members whose names uniquely match an issuer in a verified complete opening. The observation records the exact edition and PDF digest. It leaves other issuers and other dates outside that route.

For a historical day, run `date_range --blind` once for each root, using `--start "$DAY" --end "$DAY"` and the same work directory. Pass the two returned run IDs to the checkpoint replay. The example uses the approved pilot registry and the retained bodies at `/evidence/bodies`.

```sh
python -B - "$DAY" "$ROSTER_RUN" "$PUBLICATION_RUN" <<'PY'
from datetime import date
from pathlib import Path
import sys

from rebuild.listings.date_range import roots_and_profiles
from rebuild.listings.pilot_schedule import PROFILES, ROOTS
from rebuild.listings.range_member_channels import refresh_mg_routes
from rebuild.listings.runner import connect

day = date.fromisoformat(sys.argv[1])
roster, = roots_and_profiles(ROOTS, PROFILES, ['mg-executive'])
publication, = roots_and_profiles(ROOTS, PROFILES, ['mg-publication'])
with connect() as connection:
    snapshot = refresh_mg_routes(connection, sys.argv[2], roster, (day, day),
                                 sys.argv[3], publication, (day, day), day, Path('/evidence/bodies'))
    print(snapshot)
PY
```

The `judiciary-directory` member run replays the CNJ profile and TRF6's official navigation to the administrative Editais index. The registry can record a verified TRF6 route while its date coverage remains partial. Dated rows are publication leads. Opening and contest linkage still require separate source evidence.

### SEPLAG contest galleries

The scheduled MG active recruitment check sweeps the verified numbered edital gallery links on SEPLAG's `Concursos Públicos` page in slices of up to eight galleries. It resumes the same PostgreSQL observation across daily claims, reuses the evidence directory and gives each claim separate roster and gallery exports. It retries an incomplete roster or gallery once. The daily observation remains `incomplete` after every listed gallery is checked because other authorities and unlisted contests remain outside this scope.

To run the same sweep separately, use the approved source registry and reuse the same observation, dates and work directory on each invocation.

```sh
python -B -m rebuild.listings.range_mg_sweep \
  --roots /inputs/roots.json --start 2026-11-09 --end 2026-11-17 \
  --observation seplag-sweep --work /evidence --max-tasks 12 --seconds 95
```

The date range identifies the observation and provides the cutoff year for edital captions. The sweep starts at the state directory, replays the saved navigation to SEPLAG and binds each gallery checkpoint to the exact roster receipt. It follows the official pagination links until the gallery ends, recording each verified page and the documents and PDF links listed there. It reuses retained successful responses on retry. Use `--retry-gaps` to grant one additional attempt to galleries with a persistent gap. The JSON report gives the roster and gallery run IDs and the names of the corresponding checkpoint exports. `pending` indicates remaining tasks, `partial` indicates unresolved galleries, and `complete` covers the numbered links in that roster snapshot.

The gallery receipts distinguish edital year and terminal-looking captions from current activity. Current activity stays `unverified` without an independently qualified source. The sweep retains leads in PostgreSQL and the local evidence export for downstream intake. The gallery coverage leaves other official channels and contests omitted by SEPLAG open.

For date-qualified notices, follow the scoped handoff only after exporting the range:

```sh
python -B -m rebuild.listings.range_handoff --work /evidence \
  --policy /inputs/notice-scope.json --output /evidence/notice-followup
```

The handoff verifies PDF, page text and checkpoint identity before using the official links printed in the notice. Each linked source requires approved authority scope. The separately reviewed institution-directory pass can discover dated órgão and banca records from official institution homepages:

```sh
python -B -m rebuild.blind.handoff_directory_week \
  --policy /inputs/official-institution-roots.json \
  --start 2026-11-09 --end 2026-11-15 --output /evidence/institution-followup
```

The independent evaluator verifies exports and retained evidence. Only the historical invocation receives the frozen answer key. A new week starts from the reviewed root projection, the reader configuration and an explicit date window. The saved historical request plan would replay known descendants and therefore cannot test fresh discovery.
