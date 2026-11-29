# Redeploying iaia from a tagged commit

**Status:** prepared 2026-11-28. Stage 0's capture and matching ran on 2026-11-29 (results below); nothing on iaia has been changed. Stages 1–3 depend on what stage 0 finds and are written as procedure, not as final commands. Gates (c) and (d) of the [refactor plan](refactor-plan.md) only measure new code after this redeploy, so phase 4 steps 4.6–4.9 wait for it.

## What runs today (iaia inventory of 2026-11-27)

The workers do not carry code in their image. Each runs `dentro-documents:50f11e5` (built 2026-11-05) for its Python and OCR tools, and mounts a release tree read-only at `/opt/dentro`, set through `DENTRO_RELEASE_ROOT` in `rebuild/automation/compose.yaml`. Redeploying a worker therefore means pointing it at a different tree; the image stays.

- **18 running worker containers use 13 different release trees.** The trees are copied directories under `~/dentro-*.<random>/`, not git checkouts, so the inventory cannot say which commit each one is.

  | Release tree mounted at `/opt/dentro` | Containers |
  |---|---|
  | `dentro-edition-catalog.Zt4LJ2/releases/37b81d0` | `stabledailyedition-catalog-daily-opening`, `-reconcile`, `-references` |
  | `dentro-act-qa.YfnLa3Zt/release` | `dailycatalog-source-dou-intake`, `stabledailyedition-source-full-edital` |
  | `dentro-retained-originals.CRe6Ihpl/worker-v2` | `official-annexes-events`, `official-annexes-inventory` |
  | `dentro-workplace-capacity.iCPWgl/sender` | `autopreview24-catalog-deliver` |
  | `dentro-ciga-proof.NEPDXqWr/scout` | `dailycatalog-deepseek-source-scout` |
  | `dentro-ciga-proof.szgD6Lpy/source` | `dailycatalog-source-recheck` |
  | `dentro-calendar-font.0sd8O3f3/discovery` | `dailycatalog-source-scope-discovery` |
  | `dentro-daily-20261118.aSyPUw/source` | `dailyofficial20261118-source` |
  | `dentro-pncp-recruitment.fBiBfizE/source-v2` | `pncp-national-contracts` |
  | `dentro-ciga-editions.ybg1VINy/source` | `sc-archive-history-archive-catchup` |
  | `dentro-archive-sp.tXPACIAq/worker` | `signed-dossier-dossier-daily` |
  | `dentro-unimontes-all.T5RGXs/release` | `signed-dossier-dossier-department-chain` |
  | `dentro-ciga-finality.xh3Hki4a/intake` | `stabledailyedition-catalog-official-acts` |

- **9 single-file overlays** replace modules inside those trees with files from other directories, for example `events/act_snapshots_evidence.py` (three containers), `catalog/lifecycle_wire.py` (two), `events/lifecycle_document_scope.py`, `events/act_snapshots.py` and `listings/source_portal_html.py`.
- **Compose projects** such as `dentro-dailycatalog` combine one `compose.yaml` with up to about 40 override files from other temporary directories. Every path and DSN in `compose.yaml` comes from `${VAR:?}` variables that were set in the shell when each project was started; those values are not in any file this repository has.
- **The bare repository** `/home/iaia/git/dentro.git` (this checkout's `origin`) has `main` at `6564da4` of 2026-11-01, 945 commits behind the current head.
- **GPU:** Dentro shares iaia's GPU with Cisca and BH Maps. Nothing in this runbook changes the NVIDIA toolkit, Docker, cgroups or systemd, and it starts no GPU service (see AGENTS.md).

The inventory is a day old; stage 0 re-reads what actually runs.

## Stage 0 — know what would change (read-only on iaia)

1. **Capture the live code.** Copy `rebuild/infra/capture_release_manifests.sh` to iaia and run it there. It changes nothing. It prints each running Dentro container's mounts and environment variable names (not values), and a git blob id for every code file in each tree and overlay mounted at or inside `/opt/dentro`.

   ```sh
   sh capture_release_manifests.sh > dentro-releases-$(date +%Y%m%d).txt
   ```

   Bring the output file back to this checkout.
2. **Match it against history** (here, not on iaia):

   ```sh
   git rev-list --objects --all | cut -d' ' -f1 | git cat-file --batch-check='%(objectname) %(objecttype)' | awk '$2 == "blob" {print $1}' > all-blobs.txt
   ```

   ```sh
   git ls-tree -r <tag> --format='%(objectname)%x09%(path)' > tag-tree.txt
   ```

   ```sh
   python3 -m rebuild.infra.match_releases dentro-releases-YYYYMMDD.txt all-blobs.txt tag-tree.txt
   ```

   For each tree and overlay it reports how many files equal the tag, how many are other committed versions, and which files are in no commit. **A file in no commit exists only on iaia; the redeploy would drop it.** Each one must be committed, or dropped on purpose with a reason, before stage 2. Files that are older committed versions show what each worker will change in behavior.
3. **Phase-0 tools are in git** (done 2026-11-28, commits `85b27014` and the one that adds this runbook): the backup, inventory, capture and matching scripts, the suite runner, the pinned requirements and the gate tools.
4. **Decide what goes in the tag.** GPT's uncommitted changes (`listings/daily_dou_page_scope.py`, `supplemental_archive.py` and their tests, and `backend/app/*`) are not in any commit. If step 2 shows that a live worker runs them, they must be committed first; otherwise the tag leaves them out.
5. **Create the tag** on the chosen commit (for example `release-20261128`), and get it to iaia. Pushing to `origin` (iaia's bare repository) or to GitHub is Bruno's decision; a `git bundle` copied over is the alternative that pushes nothing.

## Stage 0 results (capture of 2026-11-29T02:10Z, matched against `82437ffb`)

**What was captured:** 17 running containers mount a tree at `/opt/dentro`: 13 release trees and 6 single-file overlays, the same set as the 2026-11-27 inventory. Every file was found; none was missing.

**GPT's uncommitted drafts are not live.** Every tree runs a committed version of `listings/daily_dou_page_scope.py` and `test_daily_dou_continuation.py`, and one runs a committed `supplemental_archive.py`; none runs the working-tree drafts. The tag does not need them.

**All 6 overlays are committed versions** (two equal `82437ffb`, four are older commits). 8 of the 13 trees contain only committed files.

**10 file versions were in no commit,** in 5 trees. All 10 were copied back (`dentro-live-uncommitted.tar`, each file's blob id matching the capture), compared with every committed version of the same path, and with `82437ffb`:

| File | Live in | Finding |
|---|---|---|
| `listings/national_source_leads.py` | `catalog-official-acts` | adds `municipal_identity` and `municipal_uf`; both are in `82437ffb` unchanged |
| `listings/range_content.py` | `source-recheck`, `archive-catchup`, `pncp-national-contracts` | adds the `page=` option to the PDF text reader; in `82437ffb` unchanged |
| `listings/scope_onboarding.py` | same three | adds an advisory lock before scheduling; in `82437ffb` unchanged |
| `catalog/daily_notice_delivery.py` | `source-recheck`, `archive-catchup` | the reviewed-scope PDF size allowance; in `82437ffb`, importing from `transport.spool` since 4.4a |
| `listings/range_directory_edition.py` | `source-scope-discovery` | older: lacks the verified-no-edition coverage block `82437ffb` has; nothing live-only |
| `listings/range_municipal_referral.py` | `pncp-national-contracts` | a draft of `3ece7291` (same minute), with a looser type check; every commit has the strict one. Both versions reject a proof without a daily reader with the same `ValueError`; only malformed types differ |
| `listings/range_sources.json`, `pilot_sources.json` (2 versions each) | `source-recheck`, `archive-catchup`, `pncp-national-contracts`; `catalog-official-acts` | strict subsets of `82437ffb`: no entry only live, no shared entry different |

**Conclusion:** deploying `82437ffb` loses nothing that runs on iaia. Every uncommitted live file is an earlier draft that a commit supersedes.

**What deploying it changes in behavior,** beyond the refactor itself:
- the five workers above start scanning roots they do not scan today: TCDF via SINJ, the DF legislative diary (DCL) and the SP CLIC executive index; `catalog-official-acts` also gains the Acre, Roraima and Tocantins official diaries, with their state scope bindings;
- `source-scope-discovery` starts recording verified no-edition days for directory editions;
- every tree is 300–650 files behind `82437ffb` in other ways (the refactor, and features committed after each tree was copied). Stage 2's canary is how those are observed.

## Stage 1 — prepare, still without touching a worker

1. **Back up both live databases and the mounted files** with the phase-0 scripts, and wait for `COMPLETE`:

   ```sh
   sh backup_live_databases.sh
   ```

   ```sh
   sh backup_live_files.sh
   ```

2. **Check out the tag into a fixed, read-only directory**, never into a `~/dentro-*.<random>` one:

   ```sh
   mkdir -p ~/dentro-releases/<tag> && git --git-dir ~/git/dentro.git archive <tag> | tar -x -C ~/dentro-releases/<tag> && chmod -R a-w ~/dentro-releases/<tag>
   ```

3. **Prove the tree runs in the worker image, offline:** every entrypoint the workers use imports, and the suite passes in that image.

   ```sh
   python3 rebuild/infra/run_suite.py --image dentro-documents:50f11e5 --output report.json
   ```

## Stage 2 — one canary worker

Choose the canary from stage 0's results: a worker whose tree matches the tag except for files the refactor moved, with no overlay, that only reads evidence (`dailycatalog-source-dou-intake` mounts its evidence read-only and is a candidate).

The recreation step is **not written yet**, because it depends on how each project's variables were set: either they can be rebuilt from `docker inspect` of the running container (image, command, user, limits, networks, secrets, mounts, and environment values, which the inspect shows on the host), or the override files already hold them. Whichever it is, the procedure is fixed:
1. stop the old container and keep it (rename it, do not remove it), so rollback is `docker start` of the old one;
2. start the replacement with the same configuration and only `/opt/dentro` pointing at `~/dentro-releases/<tag>`, and no overlays unless stage 0 decided to keep one;
3. watch it through at least one full interval: its log, its checkpoint rows and its receipts must look like the old container's;
4. if anything differs unexpectedly, stop it and start the old container again.

## Stage 3 — the rest, one at a time

Repeat stage 2 per worker, catalog previews last. After the preview the local tunnel reaches (`localhost:18129`) runs the tag, run gate (c) (`python3 -m tools.catalog_snapshot --compare docs/verification/dentro-rebuild/evidence/catalog-snapshot-20261127.json`) and gate (d) (recall on the national answer key). Only then does phase 4 continue with 4.6.

**Open:** which preview stack the `18129` tunnel reaches (the inventory shows `autopreview23`, `autopreview24`, `autopreview-live`, `autopreview-ui` and two `rebuild-preview-*` stacks running).
