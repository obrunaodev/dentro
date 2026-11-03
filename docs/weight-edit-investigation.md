# Training-free weight-edit investigation

## Outcome

The diagnosis did not identify a defensible weight edit. No candidate weights
were created, no production weights were modified, and no edited-model or
held-out inference comparison was run. Production extraction continued while
the audit ran in a CPU-only container with no network or GPU access.

This is a negative investigation result, not evidence that weight editing can
never help. It establishes that our rejection status combines different failure
types and is not a sufficient optimization target by itself.

## Published method inspected

The [published experiment](https://github.com/RikiyaT/lm_understand-logs/blob/main/exp8_math/README.md)
used forward-pass probes, hidden states and MLP activations to locate a
repetition direction in Qwen3.5-0.8B. Its successful edit changed selected
columns in layers 15 and 19. It was not a generally applicable OCR patch.
The reported 50-pass investigation took 20.3 hours, including a 4.7-hour server
interruption; avoiding training did not make the investigation instantaneous.

The [published tensor manifest](https://github.com/RikiyaT/lm_understand-logs/blob/main/exp8_math/runs/p50c/edit/manifest.json)
names two bfloat16 matrices of shape 1024 by 3584. Read-only inspection of
Dentro's actual Qwen3.8-27B GGUF found architecture `qwen35`, a declared block
count of 65, and 89,128,960 elements in each selected layer's `ffn_down.weight`.
Layer 15 is Q4_K; layer 19 is Q6_K. The published directions and tensor edits
cannot simply be transplanted into these matrices.

Transplanting that patch was the strongest concrete alternative considered.
It was rejected because neither the model-specific tensor edit nor its diagnosed
repetition mechanism was established for our model. Arbitrary tensor scaling
would not be a supported reproduction of the experiment.

## Actual failures audited

The audit reused the retained difficult diary page and three saved outputs:
the deployed Qwen3.8-27B Q4 full-page and four-region results, and Strata's
supported Qwen3.6 four-region result. The original PDF was rendered and visually
inspected; native text and fresh Portuguese/English Tesseract OCR were obtained
through the existing extraction image. Acceptance rules were not changed.

| Candidate | Consecutive repeated blocks found | Numbers absent from both native text and OCR | Numbers absent from OCR alone |
| --- | --- | --- | --- |
| Qwen3.8-27B, full page | None | `0501` | `0501`, `2247751` |
| Qwen3.8-27B, four regions | None | `3100` | `3100`, `2247751` |
| Strata/Qwen3.6, four regions | None | None | `2247751` |

Repetition detection checked exact, case-insensitive word blocks of length
8–32 repeated consecutively at least three times. None were found in the
generated outputs, native text or OCR. This does not exclude every possible
kind of repetition or prove anything about hidden activations.

Qwen's four-region output wrote an address number as `3100`; visual inspection
shows `310`. Its full-page result introduced a phone-number group `0501` absent
from both reference extractions. Those are transcription discrepancies, not
evidence of the article's repeated-thinking behavior. The full-page Qwen result
also ended normally after 3587 output tokens rather than hitting its 4096 limit.

The source visibly contains the publication identifier `2247751`. Native text
and all three models retain it, but Tesseract does not. Its confidence was
94.67. For the Strata result, unique-word agreement with OCR was 94.13%, above
the production threshold of 90%, and this one identifier was the only generated
digit group absent from OCR. The rule requiring every generated digit group
to appear in OCR therefore rejected at least one correct numeric transcription.
That does not establish that every other word in the result is correct.

The raw native extraction is 30,634 characters and OCR is 13,903 characters;
these lengths are not reliable measures of completeness because text layers,
ordering and extraction layout differ. The audit exposes lexical agreement and
coverage separately and does not turn them into an accuracy score.

## Engineering implication

There are real model transcription errors and a verifier false rejection in the
same sample. Improving a binary accepted/rejected score by editing weights could
reward copying an OCR error or suppressing a correct identifier. A trustworthy
edit experiment needs independently checked targets and a diagnosed behavior
before causal tensor edits and held-out comparisons.

The verifier issue is recorded here but was not fixed as part of this weight-edit
investigation. Production validation thresholds, publication policy, model
configuration and raw document retention remain unchanged. No training,
additional packages, GPU experiment, host maintenance or service restart was
performed for this investigation.

## Reproduction and evidence

`tools/audit_pdf_transcription.py` accepts a PDF, page number and a JSON object
mapping candidate names to transcription strings. Run it inside an existing
Dentro extraction image, with `PYTHONPATH=/app/backend`; it writes private JSON
containing the independent references and the audit. It refuses an existing
output file. The helper does not query the database or edit weights.

Seven unit tests cover repetition versus recurring headers, numeric disagreement
versus OCR-only omissions, denominator semantics and invalid inputs. The real
container run exited 0 with `OOMKilled=false`. Poppler reported non-writable
font-cache directories but completed rendering, which was visually inspected.

Private source/output evidence is retained at
`/Users/bruno/.local/state/dentro/weight-edit-investigation-20261103` and
`/home/iaia/dentro-weight-edit-investigation/transcription-audit`.
`report-final.json` is the final bare-metal audit; it matches the local
`report-v2.json` recomputed with the tested helper. The source weights were mounted read-only
for metadata inspection. Dentro's GPU services and Cisca retained their running
state throughout this investigation; BH Maps was not started.
