# D4 literal vision qualification on iaia

On 17 November 2026, the pinned Qwen model read `18ª` from a 51 × 25 pixel crop of the retained Diário Oficial scan. An independent visual read and the previously qualified native counterpart agreed on that literal. The surrounding image was 448 × 62 pixels. Both runs used the same PDF bytes, the same two 200-DPI images and GPU 0. The benchmark did not create an approved extraction, fact or catalog entry. [Native counterpart verification](d32c-native-copy-verification.md)

| Measurement | Model default | Literal-only profile |
|---|---:|---:|
| Client time, including cold load | 47.765 s | 29.640 s |
| Ollama model load | 36.456 s | 28.438 s |
| Generated tokens | 256 | 10 |
| Ollama generation time | 10.419 s | 0.385 s |
| Peak GPU 0 memory sampled | 17,132 MiB | 17,122 MiB |
| Final result | `length`, empty transcript, unresolved | `stop`, `18ª`, candidate only |

With the default request the model spent the entire token budget on reasoning. It returned no literal. The validator preserved the raw response and rejected it. The literal transcription request now explicitly sends `think: false`. A fresh profile digest binds the behavior in the exact request, persisted physical retry identity and one-use admission claim. The old profile and response retain their original identities. Expanding the token budget would keep spending time on reasoning for an exact copy task. The request uses the same cap, prompt and image hashes. [Ollama thinking controls](https://docs.ollama.com/capabilities/thinking)

The gateway recorded one start and one completion for each request. The corrected trial produced no thinking text and had no active or ambiguous call at shutdown. Independent architecture review verified profile identity and permit binding before the second run. The reviewer's binding suite returned `Ran 4 tests in 0.004s` and `OK`.

The new regression tests returned `Ran 2 tests in 1.050s` and `FAILED (failures=2)` against the old code. Running the corrected code in the pinned Dentro extraction image returned `Ran 31 tests in 18.329s` and `OK` for the native pixel, gateway and binding suites. The temporary iaia client rendered the scan successfully and emitted Poppler errors on the broader digital PDF suite. The full suite used the Dentro extraction image already qualified in the [combined replay](d4-combined-verification.md).

The corrected dispatch, readiness and review modules also returned `Ran 26 tests in 97.698s` and `OK` with the isolated PostgreSQL and S3 volumes. A cold SeaweedFS start initially let signed reads through before the first signed write was ready. The test replay waited for a current lock-ring event and completed a signed upload and digest check before entering the suite. Both volumes were preserved and only the test containers were stopped after the replay. [Storage readiness evidence](../../../rebuild/storage/README.md)

## Runtime and recovery

- Ollama `0.40.13`, `qwen3.8:27b-q4_K_M`, manifest `25b843619e944cd0ae6069f94ff4e5e26a16e109ccbc0a66a0f05979ed70098e`. The operator verified the archived original manifest and its six referenced artifacts before inference. Installed weights were mounted read-only.
- Source SHA-256 `05a7558ef246bf8058a9c098f7e188f53e325d0ecec2dffd41b3645fbd6a9001`. Target PNG `ae143a8051370b78c8ca6558ec17e6f1a78d21d83221af3eeba4d29bf762bbe2`, context PNG `aa8978f447a9603fc592f9898355ea1e5d68fdaeeea7b7771d28eb778569b0f4`. Original profile `40ef1b474b2176d907a6b7d1737fe589735f91afed8234342c7d09f629a6e9a5`, corrected profile `e9c686f0cc9530cef25ed0c008f7308bac01e3263f3d055b91b7b5b1b44695e1`.
- The host's existing admission lock remained held through model teardown. Each trial used its own internal Docker network with no host listener and a candidate Ollama container with only GPU 0. GPU 1 remained at 2 MiB during inference. CPU extraction and native evidence stay ahead of vision. Parallel throughput on both cards and broader accuracy remain unmeasured.
- BH Maps was paused and restored on the original container. The preliminary launch attempts ended before inference because the model directory required the service UID and the initial client lacked Pillow. The corrected client rendered the exact crop before the next pause. Candidate containers and networks were removed and both GPUs reported 2 MiB after teardown before BH Maps restarted. All nine starting containers were again running. The only other sampled state change was the regular Dentro database backup restart. No running Cisca runtime or Dentro production configuration was edited.

Detailed receipts, raw responses and sampled GPU metrics are retained on iaia under `/home/iaia/dentro-date-range.R4Z6StTr/unseen/d4-qwen-qualification-verified-client` and `/home/iaia/dentro-date-range.R4Z6StTr/unseen/d4-qwen-literal-profile`. The second response SHA-256 is `d672348468b9b51e78691c41d93da719239480dad85253ac32c290c56355c883`.
