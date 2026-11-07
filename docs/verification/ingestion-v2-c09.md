# C09 — organizer rendering and document ownership

Starting commit: `21704fd` on `codex/c08-independent`. Work was isolated in `codex/coverage-c09`; no unrelated drafts, production routes, production data, GPU services or application images were changed.

## Result

**Partial.** An already verified institution-to-organizer edition link can now carry a reviewed exact-event browser capture into the same edition and create separate PDF ownership permissions. The actual CGU institution-to-edition link and automatic event recipe acquisition are not established. Therefore this does not establish that the running crawler finds or owns CGU's documents.

The new event admission requires the current exact institutional link, its confirmed notice and canonical workspace; a conflicting explicit notice in the event title is rejected. The existing archive replay checks the page, script, rendered DOM and exact event JSON. Only PDF URLs that appear as matching literals in both the event JSON and rendered content receive individual permissions. Navigation, headers, footers, sidebars, templates and social hosts cannot provide a matching publication anchor. The event record still preserves the HTML variants as observed links; they are not granted or processed by this new path.

Each PDF permission is checked again against the current event head, exact link, parent authority and canonical workspace before download or application. A changed event or parent immediately prevents use of the old permission; refresh can create the replacement without inventing a new edition. Browser requests that the exact-page permission denied are recorded as `organizer_render_dependency_denied`; no new host or endpoint permission is granted by that observation. Transport timeouts retain the queue's bounded retry and error reason. After attempts are exhausted the queue's explicit dead-job retry remains available; it is not an infinite automatic retry.

## CGU evidence and unresolved handoffs

On 2026-11-07, a disposable CPU-only browser container rendered the exact Cebraspe CGU page, then used a separately observed denied request to capture only its exact event API and exact script. The script digest matched the previously retained original script. The capture contained **ten** matching publication variants: five PDF and five HTML, including a later amendment not present in the previous eight-variant capture. The retained [capture](ingestion-v2-c09-cgu-capture.json) contains the rendered DOM and browser's API/script receipts. This capture is a point-in-time observation, not a complete historical inventory or lifecycle determination.

The worker replay uses this real captured event, the earlier archived shell and matching script, and a **synthetic verified institution edge and explicitly configured event recipe**. It proves that, under those prerequisites, five PDF grants join the parent workspace on both SQLite and PostgreSQL. It does not prove that Dentro independently established the actual CGU edge or configured this recipe.

The retained actual CGU institutional page links to both the Diário Oficial article and Cebraspe, but its extracted organizer link has the heading `Concurso Público` and no explicit edital number. The current exact-edition relationship correctly returns `edition_relationship_unconfirmed`, so it does not create the organizer link needed for automatic acquisition. A further engineering change must verify the relationship using the institution's surrounding publication evidence and a current, independently verified matching Diário Oficial edition, with ambiguity and revocation tests. Merely treating a shared paragraph, hostname or organizer name as proof would be unsafe.

The browser's exact-page request also blocks the cross-origin event API, as designed. The existing `auxiliary_event` reader only operates with an explicit reviewed endpoint, JSON-field mapping, script digest and capture policy. Automatically discovering and validating that finite recipe for a newly observed organizer page remains unimplemented. A denied browser request alone is not a grant and does not establish script attribution.

The basic real institution-to-event chain is therefore not complete. The TCE-MG latest-document investigation was not advanced under C09's prerequisite; its current lifecycle and completeness remain **unknown**. The old C08 limitation for multiple editions sharing an edition-scoped portal URL also remains.

## Verification

The targeted SQLite and isolated PostgreSQL gate, including actual CGU capture replay, parent/event revocation and contradictory edition title, reported:

```text
Ran 15 tests in 25.785s

OK
```

After the final canonical-workspace guard change, the CGU replay, competing-workspace and permission-revocation tests reported:

```text
Ran 10 tests in 15.477s

OK
```

The final exact-download, denied-dependency and timeout/retry tests on SQLite and PostgreSQL reported:

```text
Ran 6 tests in 10.107s

OK
```

An earlier broader isolated SQLite/PostgreSQL regression run, before the final canonical-workspace guard, reported:

```text
Ran 132 tests in 291.115s

OK
```

The canonical-workspace guard initially exposed a missing import; it was fixed before the final targeted gate. No production deployment or live ingestion was performed. A host-wide organizer whitelist was rejected because the same banca serves unrelated concursos and a broad permission would not prove document ownership.
