# Qualified direct PDF bridge

Implemented and tested in isolation on 2026-11-17. This is a backend/CLI bridge; no browser interface or deployment is included. Manager-owned actual TRF4 source admission and the native-copy literal proof have separate receipts.

The existing C2 exact-page qualification did not previously enter D1: `evidence.source` required a route-bound `handoff-v1` listing version and acquired attachment receipt. The new `qualified-direct-pdf-v1` adapter admits one already qualified official PDF without fabricating an HTML listing, a notice URL or notice-derived discovery. Its C page evidence explicitly records `reviewed_direct_acquisition` and the exact qualification ID.

Inputs contain the adapter, positive revision, one exact URL, and `direct: {qualification_id, policy}` holding the existing reviewed C2 policy. Existing route registration checks current C2 authority before activation. The route's effective interval is exactly the qualified publication date. Normal `listings.runner --active-route --source ... --listing ...` acquires the resource; existing `evidence.cli`/`promote` and D2 enrollment consume its retained version. `routes.recover` records a distinct `activate_direct` event with qualification ID, URL and digest; it preserves generation comparison, lost-acknowledgment handling and revocation. Direct activation does not claim an independently observed HTML link.

Authority uses the existing canonical `inventory.qualifications.exact_issue` selection, including the latest overlapping publisher review and latest exact-page observation, plus `publisher.current_anchor` against current C1 policy, seed and directory membership. A newer successful roster containing the same verified issuer can preserve the historically anchored relationship; an unresolved check, removed/changed issuer, superseding review or ambiguous latest observation withholds the old proof. There is no invented C2 active pointer. The route explicitly selects its qualification and must be reconfigured/revoked when appropriate; an old active route cannot override canonical C2 supersession.

Current authority checks and commits share locks with the real writers: shared C1 seed/directory advisory locks precede a scoped issuer/publisher C2 advisory lock, followed by route locks. `publisher.qualify` uses the exclusive C2 side; direct readers use its shared side. No global publisher-table lock is introduced. Actual PDF fetch/hash verification precedes authority/route locks. The historical first-origin check uses its exact immutable receipt metadata after current complete bytes have been verified; it grants no current authority.

The default transport reuses bounded public HTTPS with the exact qualified URL as its complete allowed destination list. Unsupported redirects, URL/type/hash mismatch, missing bytes and expired acquisition deadlines cannot produce an acquired observation. The actual PDF bytes must match the current qualification's digest; changed bytes require a fresh C2 review. A failed acquisition leaves the scan uncompleted and publishes no new material. Requalification and reacquisition of unchanged bytes preserves the publication/material identity, original origin and shared native cache. A genuinely changed body creates a new material version after qualification while retaining the prior bytes/version.

Existing content-addressed C bodies, C scan/page/item/version/candidate ledgers and D1 objects are reused. PDF bodies are not copied into listing-page JSON or a parallel queue. No migration was added. Native text/facts, act association inside a multi-act PDF and broad gazette coverage are not approved by this bridge.

Actual command:

```sh
python3 -B -m rebuild.repair.run \
  --instance autonomous20261117 \
  --password-file /tmp/dentro-autonomous-20261117-1050/iaia/app_password \
  --storage-network dentro-autonomous-20261117-d1_clients \
  --storage-credential-file /tmp/dentro-autonomous-20261117-1050/storage/clients/public.json \
  --storage-endpoint http://s3:8333 --storage-bucket b31-official-synthetic \
  --models-root /tmp/dentro-autonomous-20261117-1050/models \
  --models-manifest /tmp/dentro-autonomous-audit-20261117-1050/docling-model-manifest.json \
  -- -B -m unittest rebuild.listings.test_direct rebuild.listings.test_listings \
  rebuild.listings.test_routes rebuild.listings.test_durable_handoff \
  rebuild.evidence.test_source_metadata -v
```

Actual output:

```text
Ran 49 tests in 3.769s

OK
```

Twelve new tests use a retained official TRF6 C2 page under unique test publisher/source keys, real isolated PostgreSQL 16, real configured S3 and actual Poppler metadata/extraction. Retained receipts are injected only at the HTTPS I/O boundary; these tests do not claim a new live fetch or qualify TRF4. They cover normal C→D1→D2, unchanged repeat with zero requests, changed-body qualification boundaries, historical version/origin preservation, native cache reuse after a current-generation change, receipt/URL/date/type/hash mismatch, foreign qualification receipt rejection, current C2 supersession, latest unresolved C1, route withdrawal during transfer, final SQL rollback/resume and metadata reads without raw PDF selection. Page evidence must explicitly identify the same qualification and `reviewed_direct_acquisition` kind as the source binding. Two connections demonstrate a normal C2 writer actually waiting on an advisory lock, and a new review committed during real S3 I/O causing the final promotion fence to reject the old pointer. The other 37 tests retain existing listing, route, durable handoff and D1 metadata behavior.

The retained source is `docs/verification/dentro-rebuild/evidence/c21-tribunal-diary-trace/dou-2025-07-31-section-3-page-212.pdf`, digest `120aba06f79735b4faf114d0122041aeb86f8ead7755a064d53b65e943a7f0f3`. pypdf emits its existing optional-fontTools warning for one CFF font; no package was installed, the existing C2 native assertions passed, and actual Poppler extraction was exercised separately. An initial rollback test used an unsupported test connection constructor argument; it was corrected before the final passing run. Later test runs clean their own route/C2/native-run/origin rows and preserve original registry rows. Seven first-trial namespaces remain in the disposable candidate at the manager's explicit instruction; all use `direct-test-*` publisher keys and `direct-*` route keys, with no original C1/C2 or actual TRF4 row changed. Their shared verified bodies were not deleted.

Strongest alternative considered: teach a fabricated handoff notice to point at the certified PDF. Rejected because the acquisition must preserve its actual qualified-direct origin, current authority and transport receipt rather than invent notice discovery. A separate direct-document storage/queue architecture was also unnecessary because existing ledgers can represent the actual observation.
