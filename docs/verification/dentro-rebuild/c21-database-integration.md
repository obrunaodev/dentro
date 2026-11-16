# C2.1 · Publisher relationship and exact issue qualification

**Status:** implemented and single-worker verified on the isolated iaia candidate; independent Astra review is deferred. This is not an accepted delivery card.

## Stored assertions

The reviewed data in [`tribunal_policy.json`](../../../rebuild/publishers/tribunal_policy.json) records the CNJ directory scope, policy digest, exact TRF6 profile URI, publisher, administrative-act scope, evidence links, and a one-day effective observation bound. The database retains the C1 directory revision and membership used as its anchor. Import requires the latest C1 check to remain observed under the reviewed C1 policy, the exact profile to remain in that latest roster, and C1's retained directory-to-profile membership proof to identify the same institution. A later failed check or a changed policy withholds a new qualification.

The reader record is separate from the relationship. It identifies Edital Presi n. 14, its issuing authority, act date, DOU publication date, Section 3, page 212 and the SHA-256 of the exact retained PDF page. Import re-extracts the PDF bytes with the already installed pypdf runtime and checks the issuer, act identifier, act date, publication date, section and exact URL page/date locator against the extracted text and bytes. The saved extracted text is not an import input. One issue qualifies only that issue; it supplies no continuous historical range.

The operator CLI can import with `publisher.py --policy ... --pdf ...` or report retained evidence with `publisher.py --policy ... --report`. The report rechecks current directory and policy gates. If either gate fails, it labels retained qualification rows historical/withheld and leaves their source bytes and history intact. This capability has no API or browser interface.

The isolated iaia migration sequence appends 0016 and 0017. It reuses `dentro_iaia_institution_document` for exact source bytes and the existing PostgreSQL migration runner. No package, live service, remote database or GPU change was made.

## Verification · isolated iaia candidate · 16 November 2026

The candidate network was `dentro-rebuild-b11-review20261116b-iaia_database`; the application secret came from the owner-only `/tmp/dentro-b11-review20261116-2/iaia/app_password`. The existing institution runtime image (`sha256:4c0a730a069f4df9bbc09721a06a547dda8622788125c461687d3e45f0135be7`) was reused. No new service or dependency was installed.

Migration command: `python3 rebuild/migrations/run.py --namespace iaia --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b`. It returned `PASS: iaia migrations applied=2 total=17`; an immediate repeat returned `PASS: iaia migrations applied=0 total=17`. The focused unit command was `docker run --rm --pull never --platform linux/amd64 --read-only --cap-drop ALL --security-opt no-new-privileges:true --memory 384m --cpus 1 --pids-limit 64 --tmpfs /tmp:size=16m --mount type=bind,src=/Users/bruno/projects/dentro,dst=/workspace,readonly --workdir /workspace/rebuild/publishers --entrypoint python sha256:4c0a730a069f4df9bbc09721a06a547dda8622788125c461687d3e45f0135be7 -B -m unittest discover -s /workspace/rebuild/publishers -p 'test_*.py' -v`; result: `Ran 3 tests in 0.603s` followed by `OK`.

The PostgreSQL regression runner was `python3 rebuild/publishers/run.py --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b --verify`. It passed repeated replay in one transaction, exact-issue reporting, policy-change pending status, atomic rollback after a trigger failure, latest failed-directory withholding, stale roster rejection, wrong issuer/act/date/page/digest rejection, and preservation of the before/after row snapshot: SHA-256 `d3eb5f7d21de06a5aa9d76a7465a43a39b70ff7fe9437d26023e9a7fcaf4c764`.

The importer command `python3 rebuild/publishers/run.py --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b` ran twice against the retained DOU PDF. Both runs returned the same relationship ID `4a7ea4d324f220ff2cbe39d56a39af85f1b98eee7fa7f54c9aecbc8e65942735` and qualification ID `9ce965a9f67902058bae8e47267ecde3fd59ebac027b579b9db1c795d75f4e27`. The read command `python3 rebuild/publishers/run.py --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b --report` returned `state=qualified`, `qualification_state=current_exact_issue`, and `anchor_revalidated=true` for directory revision `04a7bcbef84767991b403b42cc639d3839245991f7608ff55e1f2d4fa049fe28`. It uses one repeatable-read, read-only PostgreSQL transaction. The only qualified issue is 31 July 2025, Section 3, page 212, body SHA-256 `120aba06f79735b4faf114d0122041aeb86f8ead7755a064d53b65e943a7f0f3`.

The existing pypdf runtime logged that `fontTools` was unavailable for full CFF Type1 font parsing. The exact act, issuer, act date, publication date and section assertions were still extracted and matched from the PDF bytes; the saved extracted-text file was not used by the importer. No package was added.

**Strongest alternative considered:** infer a continuous reader period from the tribunal's publisher links. Rejected because the implementation tested one identified act and one exact issue only; no bounded list or archive reader was qualified.

## Scope boundary

This is one institutional relationship and one administrative act/page trace. It does not qualify judicial DJEN, the shared municipal publisher, pagination, archives, continuous date bounds, other acts, or a reader's completeness. A changed or failed C1 anchor makes a stored qualification unavailable as current evidence without deleting the historical record.
