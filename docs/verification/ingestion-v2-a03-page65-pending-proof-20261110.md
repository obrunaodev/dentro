# A03 — original page 65 pending proof recheck

10 November 2026. On integrated tree `54cbf08`, a copy of `/tmp/dentro-a03-assembled-result/` was rechecked with the isolated CPU image, original archived PDF and retained rejected vision response. The driver used `schedule_vision_repair`, claimed the `cached_url_reverify` job for page 65, and ran `vision_gazette_page`. It made no model request, GPU change or live catalog write.

The first driver invocation refused the job before running it because the temporary driver expected the older `cached_reverify` payload key. The snapshot copy was restored, and the driver was corrected to expect the actual `cached_url_reverify` key. The subsequent worker returned:

```json
{"page": 65, "outcome": "cached_vision_unverified", "accepted": false, "reason": "numeric_evidence_missing"}
```

The stored page retained `independent_verification=true`, verification version 3, `cached_url_reverified=1` and a `url_continuation_proof`. Its validation remained rejected, the job ended dead with `cached_vision_unverified`, and the index remained `partial`. The private resulting copy is `/tmp/dentro-a03-proof-replay/`. This is pending proof only, not page acceptance, a full edition reindex, verified act ownership, source-to-catalog attribution or deployment.

Strongest alternative: treat the positional proof as sufficient for acceptance. Rejected because the integrated policy deliberately retains the numeric-completeness rejection until a separately reviewed acceptance path validates all required evidence.
