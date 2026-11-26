# Stable browser verification for INB and Unimontes

The stable web, archive API and archive peer on iaia serve revision `5c58241f90d68030262d3cfd940d8920ecde4fbb`. On November 26, 2026, six questions submitted in Chrome at `http://localhost:18129` returned in Qwen mode. The interface presents the answer as quotations with clickable page citations.

| Role | Pay | Workplace | General registration deadline, Brasília time |
| --- | --- | --- | --- |
| INB, Analista de Sistemas | R$ 7.221,00 base, opening p. 61 | Resende/RJ, cadastro de reserva, opening p. 61. Caldas appears under other roles. | November 18, 2026, 16:00, second amendment p. 1 |
| Unimontes, História, code 01, Professor Doutor VI | R$ 4.831,81 base and R$ 8.257,49 initial total, pay table p. 5 and role p. 48 | Janaúba/MG, first amendment p. 1, vacancy table p. 48 and second amendment p. 2 | October 24, 2026, 23:59, first amendment p. 1 |

Chrome blocked external requests, including explicit probes to both publishers. The archive peer could neither resolve the publishers nor connect to a public IP. Each of the 12 displayed citations opened a local reader tab. The test checked the contest, act, document version, page and exact character offset against the reader, then matched the quotation to the physical PDF page extracted independently with Poppler. Eight retained originals passed SHA-256 verification. Five distinct PDFs were cited. The six responses took 4.09–16.10 seconds each. [Questions, quotations and reader links](evidence/stable-qwen-browser-20261126.json)

The rollout replaced the web, archive API and archive peer. It added an isolated CPU-only Qwen service and a loopback relay. Both GPUs were in use by BH Maps. All 49 catalog IDs and their revisions matched before and after. Across 137 samples during the rollout and browser tests, the homepage and catalog API each returned HTTP 200 every time. The release, Compose definitions and rollback script are on iaia under `/home/iaia/dentro-stable-5c58241.qhgvpSHY`.

The model is limited to two CPU cores and 25 GiB of RAM. After testing recovery from a stale socket, we restarted only the new model. It unloaded the weights after 90 idle seconds. A seventh browser question woke the model and returned the correct INB salary with both page 61 citations in 47.25 seconds. [Deployment, network and model verification](evidence/stable-qwen-deployment-20261126.json)

The independent daily source recheck retained its container identity and continued to restart. Its logs already contained 22 occurrences of the same unexpected `connection` argument error in `advance_federal_directories` during the two hours preceding the rollout. The existing backup container also restarted under its existing policy and retained its identity. No deployment command targeted either worker.
