# ST14 candidate sign-off

ST14 passed for the isolated cohort in the [machine receipt](observation-storage-ST14-consumers.json). Earlier partial receipts remain historical. The [write interface](observation-storage-ST14-write-interface.md), [credential split](observation-storage-ST14-credentials.md) and [race/corruption tests](observation-storage-ST14-candidate-races.md) describe the other acceptance evidence.

## Who actually received each credential

| Candidate account | Recipient and exercised operation |
| --- | --- |
| Runtime | Uvicorn served the real catalog endpoint. A second process ran the publication worker for one idle queue turn. |
| Validator | The page-validation worker checked its authority and completed one idle queue turn. |
| Migration | The normalization CLI created a two-observation planning checkpoint with its `start` command. |
| Maintenance | A dedicated psql invocation assumed the non-login owner and read the storage mode in a read-only session. |

A probe with all four secrets would verify database grants but could conceal incorrect delivery to a real program. The qualifier instead starts only these exact executables in pinned images, passes each password over stdin to a private temporary password file, checks the actual executable arguments and image IDs, and compares the complete set of PostgreSQL service login records with the intended recipients. The API and workers were candidate instances. Idle queue turns test identity and startup; they are not a replay of live jobs.

The qualifier checked all 337 running and stopped Docker containers present in its final inventory for persisted plaintext passwords, other clients in the candidate network namespace, and other containers mounting the candidate data volume or a parent directory. No additional recipient was found. The backup service, scheduler, other workers, research tools, old CLI invocations, Cisca and BH Maps received no credential issued in this run. The host administrator and the local issuer remain trusted. This evidence applies only to this closed candidate configuration. Adding a recipient, changing its executable or sharing a password requires renewed qualification.

The earlier fixture had multi-credential test harnesses. To keep them outside the service cohort, qualification used a cold physical copy of its stopped data volume, a separate network namespace and fresh passwords. The original fixture was used only as an input. The application image contained all 751 expected Git blobs under /qualified from revision f5b7b42, including the normalization CLI; the comparison found no extra files there. Both image identities and the five PostgreSQL login records are in the receipt. All four service passwords were cleared on the copy and its database exited cleanly. Live services and credentials were outside this operation.

## Equal text with opposing decisions

The new PostgreSQL regression gave two documents different identities and exactly the same page text. It verified distinct validation candidates and two snapshot slots pointing to a single stored blob. Both opportunities published while both decisions were accepted. The validator then rejected the second document. The saved catalog continued to show the first opportunity and withheld the second. Chat returned 404 for the rejected opportunity before inference. Chat for the accepted opportunity returned 200, and the captured model input contained the original text and excluded the rejected document URL.

The six-test suite ran on the disposable st14_race_close14 database under the four versioned accounts. Docker retained the runner output under dentro-st14_race_close14.

```
Ran 6 tests in 14.431s

OK
```

This closes ST14's isolated qualification. No real-sample migration, production activation or ST15 work was performed.
