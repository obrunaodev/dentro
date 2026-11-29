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

**The release:** tag `release-20261129` on `95dbfcbf`. It reaches iaia as a git bundle, with no push (decided 2026-11-29). The bundle holds the commits from `6564da4` (the bare repository's `main`) to the tag: 110,641,668 bytes, SHA-256 `b56b7f9607d53c43ebcb4258b4da2bc1553ef641ee3754064d9e045c08b49aa2`. `git bundle verify` passes here.

1. **Copy the bundle** (from the Mac):

   ```sh
   scp /private/tmp/claude-501/-Users-bruno-projects-dentro/06ac5620-a654-4eb8-a3c6-302381307933/scratchpad/dentro-release-20261129.bundle iaia@<host>:~/
   ```

2. **On iaia, check it and add the tag to the bare repository.** This adds one tag and does not move `main`:

   ```sh
   sha256sum ~/dentro-release-20261129.bundle
   git -C ~/git/dentro.git bundle verify ~/dentro-release-20261129.bundle
   git -C ~/git/dentro.git fetch ~/dentro-release-20261129.bundle refs/tags/release-20261129:refs/tags/release-20261129
   ```

3. **Unpack the tag into a fixed, read-only folder:**

   ```sh
   mkdir -p ~/dentro-releases/release-20261129 && git --git-dir ~/git/dentro.git archive release-20261129 | tar -x -C ~/dentro-releases/release-20261129 && chmod -R a-w ~/dentro-releases/release-20261129
   ```

4. **Check that every module the workers start imports from it, in the worker image, offline** (no network, read-only root). It prints `imported 17 of 17` and exits 0 when all pass:

   ```sh
   docker run --rm --pull never --network none --read-only --tmpfs /tmp --entrypoint python -v ~/dentro-releases/release-20261129:/opt/dentro:ro -w /opt/dentro -e PYTHONPATH=/opt/dentro -e PYTHONDONTWRITEBYTECODE=1 dentro-documents:50f11e5 -c 'import importlib, sys
   bad = 0
   for name in sys.argv[1:]:
       try:
           importlib.import_module(name)
       except Exception as error:
           bad += 1
           print("FAIL", name, type(error).__name__, error)
   print("imported", len(sys.argv) - 1 - bad, "of", len(sys.argv) - 1)
   sys.exit(1 if bad else 0)' rebuild.catalog.daily_updates rebuild.listings.range_handoff rebuild.listings.daily rebuild.catalog.daily_opening rebuild.migrations.migrate rebuild.listings.source_discovery_worker rebuild.listings.range_mg_sweep rebuild.listings.dossier_inventory rebuild.listings.dossier_department_chain rebuild.listings.dossier_daily rebuild.listings.deepseek_scout rebuild.listings.daily_qualification rebuild.listings.daily_edition rebuild.listings.contest_dossier rebuild.listings.archive_catchup rebuild.inventory.pncp_contract_batch rebuild.catalog.act_intake
   ```

   The 17 modules are every `rebuild.*` module the 2026-11-27 inventory shows a container starting. The same check passed here on 2026-11-29 in `dentro-ingestion-v2-cpu:test`; in `dentro-runtime:local`, which has no Pillow, the two dossier workers failed, so the image matters. The inventory shows `dentro-documents:50f11e5` with Pillow 13.0.0 and psycopg 3.3.6.

5. **Back up the database and the mounted files**, from the release, and wait for `COMPLETE` in each:

   ```sh
   sh ~/dentro-releases/release-20261129/rebuild/infra/backup_live_databases.sh
   sh ~/dentro-releases/release-20261129/rebuild/infra/backup_live_files.sh
   ```

   Both write only under `~/dentro-backups/`. The canary's database, `dentro-rebuild-b11-autopreview-live-iaia-db-1` (`dentro_iaia`), is one of the database script's two default targets; the MinIO it uses, `dentro-preview23-public-storage`, is in the file snapshot.

## Stage 2 — one canary worker

**Canary:** `dentro-dailycatalog-source-dou-intake-1` (`rebuild.listings.daily_qualification`, the daily DOU intake). Its tree, `dentro-act-qa.YfnLa3Zt/release`, holds only committed files, it has no overlay, and it mounts its evidence read-only. The same tree also serves `stabledailyedition-source-full-edital`, which stays on it until stage 3.

**Tool:** `rebuild/infra/swap_release.py` (standard-library Python, run on iaia as the user that runs Docker). It rebuilds a container from its own `docker inspect`, so nothing depends on the shell variables the compose projects were started with:
- `plan` prints what would change: `/opt/dentro` points at the release, overlays inside `/opt/dentro` are dropped (unless `--keep-overlay DEST`), and a `dentro.release` label is added. Everything else is kept: image, command, user, workdir, environment, labels, other mounts and secrets, tmpfs, read-only root, capabilities, security options, CPU, memory and PID limits, restart policy, logging, networks and aliases. Environment values are never printed. It refuses containers with GPU or device requests, privileged mode, published ports, health checks, a terminal or shared namespaces.
- `apply` saves the current container's spec (owner-only, under `~/dentro-releases/swaps/`; it contains environment values and stays on iaia), renames and stops the current container, creates the replacement under the same name, starts it and compares it with the plan. If the start or the comparison fails, it restores the original by itself.
- `rollback` restores the newest kept container, or recreates it from the saved spec if the kept container was removed.

Tested 2026-11-28 on this Mac against a container started from a compose file with the same worker template as `rebuild/automation/compose.yaml` (read-only root, tmpfs, `cap_drop: ALL`, `no-new-privileges`, limits, restart policy, log options, a compose secret, two networks, an evidence mount and an overlay): the replacement had the new tree, no overlay, the same environment values byte for byte (including one with spaces), user, secret, tmpfs and both networks with their aliases; rollback from the kept container and from the saved spec each gave a spec identical to the original; a forced start failure rolled back by itself. `test_swap_release` covers the pure parts.

**Compose must not run on a project while one of its containers is swapped.** In the same test, `docker compose up` with the project's original files removed the replacement and restarted the kept container on the old tree. With the kept container removed, `compose up` left the replacement alone, but only because the project's configuration hash was unchanged; any change to those compose files, or `--force-recreate`, would recreate the container from the old tree.

**Procedure:**
1. Read-only first, and send the output back for review (it shows paths and variable names, no values):

   ```sh
   python3 swap_release.py plan dentro-dailycatalog-source-dou-intake-1 ~/dentro-releases/<tag>
   ```

2. Note the worker's current state: its last log lines and its latest checkpoint rows.
3. Apply:

   ```sh
   python3 swap_release.py apply dentro-dailycatalog-source-dou-intake-1 ~/dentro-releases/<tag>
   ```

4. Watch at least one full interval (`--interval` is 15 or 60 seconds for this worker; give it an hour). Its log, checkpoint rows and receipts should look like the old container's; new error types or a stalled checkpoint mean stop.
5. If anything is wrong:

   ```sh
   python3 swap_release.py rollback dentro-dailycatalog-source-dou-intake-1
   ```

6. When it has run cleanly for a day, remove the kept container (`docker rm <name>-pre-release-<stamp>`), so a compose run cannot bring it back. The saved spec still allows `rollback`.

## Stage 1 and 2 results (2026-11-29, run on iaia by Bruno)

**Stage 1 passed.**
- **Bundle and tag:** the bundle's SHA-256 matched and `bundle verify` passed. The fetch added `release-20261129` (tag object `c6701f5a`, commit `95dbfcbf`), and `main` stayed at `6564da4`.
- **Release tree:** `~/dentro-releases/release-20261129` holds 2,650 files, the same number as the tag. Checked against the tag with a temporary index, none differ and none are extra, and nothing in it is writable. Running the unpack a second time fails on every file with `Cannot open: File exists`, because the first run made them read-only. Its `tar` still resets the 83 directories to writable, so `chmod -R a-w` has to run again after it.
- **Import check:** `imported 17 of 17` in `dentro-documents:50f11e5`.
- **Database backup** `~/dentro-backups/rebuild/20261129T071830Z`: `COMPLETE`.

  | Database | Restored | Dump |
  |---|---|---|
  | `dentro_vps` | 21 tables, 6,833 rows | 416 KB |
  | `dentro_iaia` | 132 tables, 162,538 rows | 67 MB |

- **File snapshot** `~/dentro-backups/files/20261129T141611Z`: first snapshot, about 23 GB from 66 sources in 48 containers; 86 secret, socket and model mounts were skipped. It was marked `COMPLETE` by hand after two problems were cleared:
  - **Digest check:** it failed on 292 of 180,410 files, all in `.edition-screen`, `.dom-es-shared` and `.sp-doe-shared`. Those caches name files by a lookup key's digest, not by their content. Sampled copies matched their live files byte for byte. The check skips them from `0d3b208f`; the release tree still has the old check.
  - **Unreadable files:** rsync could not read five bodies in `dentro-discovery-3983b95.DxHjqo/evidence/source-discovery-bodies`. They are owned by `root` with mode `600` and were written within seven seconds on 2026-11-27 13:59 (-03), while every other file there belongs to `iaia`. Each was copied in by a throwaway read-only container running as root, checked against its name, and written as `iaia`.

**Stage 2 canary passed.**
- **The worker before:** `dentro-dailycatalog-source-dou-intake-1` had been up since 2026-11-18 with no restarts, logging only `idle`. Its intake rows were `captured` 37, `held` 4 (all with errors) and `qualified` 1 (the last on 2026-11-18).
- **The plan:** it changed only the `/opt/dentro` mount (still read-only) and added the `dentro.release` label.
- **Two hours on the release:** 362 log lines, all `idle`, with no `worker_error` and no restarts. The intake rows did not change. Because the worker was idle, this proves that the release starts, connects and polls, not that it processes a publication.
- **Rollback, tested live:** it restored the kept container and removed the replacement, with no restarts.
- **Applied again:** it is kept as `dentro-dailycatalog-source-dou-intake-1-pre-release-20261129T183050`, with its spec under `~/dentro-releases/swaps/`. The swap stamp is iaia's local time (-03), not UTC.
- **Exit 137 on stop:** the old container ends with exit code 137 at each swap. It does not stop on SIGTERM, so Docker kills it after 10 seconds, just as `docker compose stop` would.
- **Next:** remove the kept container after a clean day, then go to stage 3.

**Open from these runs:**
- whether the discovery worker can read the five root-owned bodies, and whether its rows reference them;
- `backup_live_files.sh` copies a source and a source nested inside it twice (`…/evidence` and `…/evidence/source-discovery-bodies`), and it reports unreadable files only as `PARTIAL`, without naming them;
- the workers do not handle SIGTERM, so a stop during a job leaves that job's lease to expire.

## Stage 3 — the rest, one at a time

Repeat stage 2 per worker, catalog previews last. After the preview the local tunnel reaches (`localhost:18129`) runs the tag, run gate (c) (`python3 -m tools.catalog_snapshot --compare docs/verification/dentro-rebuild/evidence/catalog-snapshot-20261127.json`) and gate (d) (recall on the national answer key). Only then does phase 4 continue with 4.6.

**Open:** which preview stack the `18129` tunnel reaches (the inventory shows `autopreview23`, `autopreview24`, `autopreview-live`, `autopreview-ui` and two `rebuild-preview-*` stacks running).
