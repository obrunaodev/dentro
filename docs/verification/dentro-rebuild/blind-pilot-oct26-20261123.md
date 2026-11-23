# Blind pilot audit, October 26 to November 1, 2026

The audit ran on iaia with the 14 configured official roots, a fresh evidence directory and an isolated PostgreSQL 16 database. The date range was absent from the prior pilot audit reports checked. Acquisition received the official roots and dates. The stable preview was queried separately and supplied no acquisition inputs. No changes were made to live service configuration or catalog data.

## Acquisition and handoff

| Reader | October 26 | October 27 | October 28 | October 29 | October 30 | October 31 | November 1 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Federal DOU | Partial | Partial | Checked | Partial | Checked | Blocked | Pending |
| Federal Legislature | Partial | Partial | Partial | Partial | Partial | Partial | Pending |
| MG Diário | Empty | Checked | Checked | Checked | Checked | Empty | Pending |
| BH DOM | Empty | Checked | Checked | Checked | Checked | Empty | Pending |

The 500-second acquisition slice returned 24 of 38 checkpoints. Ten were checked, four empty, nine partial and one blocked. Fourteen remained pending. DOU gaps included edition-flag and extra-section timeouts. The October 26 TRF6 notice was listed, but official archive-copy selection was incomplete or ambiguous.

The batch handoff rejected the export because the federal legislative reader emits legitimate single-day windows while the gazette readers emit the full requested window. The receipt digests and the original export were preserved. For diagnosis, the audit replayed the 18 gazette checkpoints together. The configured scoped handoff selected no notices. This result establishes a limit of that configured handoff and does not establish that no eligible acts were published.

## Catalog trace

The independent institution-directory lane discovered six records. Four attachments were acquired. Two INB references were applicant-portal links for individual consultation or appeals. They were listed by FGV and were not retrieved as public documents.

| Finding | Stable preview check |
| --- | --- |
| INB October 28 preliminary fee-exemption results, accepted and rejected | Both organizer URLs appeared exactly once, with the same publication date, on one existing INB concurso. |
| UFMG/ICB October 27 special-assistance order for Edital 1631/2026 | Official attachment acquired. Existing contest located by opening edital number. No exact source-URL match for this order. |
| UFMG/ICB October 28 accepted registrations for Edital 1689/2026 | Official attachment acquired. No exact source-URL match and no opening numbered 1689/2026 found in the preview responses. |
| EMATER October 26 fee-exemption appeals decision | The stable preview carried one matching URL on EMATER Edital 01/2026. A separate download of the official PDF reproduced its title and opening edital number. The blind run did not rediscover it. |

The current and historical preview responses contained 47 and five entries, respectively, and 211 acts in total. No repeated contest or act IDs were present across those responses. This audit performed no new signed publication, so it did not verify signed delivery or replay idempotency for a newly discovered act. The week has no complete independent answer key, so these results do not support a recall percentage.

## São Paulo scheduled scout

The latest live receipt checked contained Cebraspe only. It was claimed at 00:13 on November 23, before the SMGE2304 fallback deployment. The live queue had used its three daily claims, so the same-receipt check remains pending.

## Retained evidence

- Pilot run ID `203df62765a44893afc858579bbdb52fda493fcf491e2b47ae85b2a7bec60e11`
- iaia evidence directory `/home/iaia/dentro-unattended-audit.NCdNlb/blind.QL87nq`
- Original checkpoint export SHA-256 `0786366ce686c53b5b32cde1b6171b007aa045b49c0780d825fe19e7162add58`
- Institutional candidate export SHA-256 `cf5c44a1c641600c7c016f81e99eba0f697d38347073b7ed6ea3043b55b7773d`
