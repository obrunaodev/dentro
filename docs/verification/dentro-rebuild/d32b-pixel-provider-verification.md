# D3.2b pixel-provider I/O preparation

Implemented and tested locally on 2026-11-17; independent review and the integrated D3.2b gate belong to their assigned owners. This is backend Python functionality only. No browser interface, deployment, actual Qwen request or model-accuracy claim is included.

`rebuild.native.pixel_vision.PixelVisionProvider(endpoint, pins, *, admitted=False, keep_alive_seconds=60, deadline_seconds=90)` implements the agreed `profile()` and `transcribe(raw_pdf, page, target_crop, context_crop)` boundary. Trusted operator configuration supplies the runtime image/version and model manifest/configuration/artifact identities. Admission defaults to false and makes no HTTP request. Enabling admission is an external operational decision for an exclusively owned, qualified runtime with an immutable model store; it is never an incoming HTTP evidence field.

The profile binds actual local Poppler/Pillow versions, fixed 200-dpi rendering, prompt, output options and configured identities. Before inference the provider checks the endpoint's actual Ollama version and exact named model manifest, using the documented [version](https://docs.ollama.com/api-reference/get-version.md) and [model-list](https://docs.ollama.com/api/tags) endpoints. Ollama's API cannot attest the Docker image ID, individual artifact bytes or external resource admission. Those require the launcher's separate verification; a matching version string alone does not qualify a runtime. Mutable shared model tags are outside this qualification.

Endpoints require an explicit private or loopback literal IP and port, with no hostname, credentials, query, fragment or source URL. HTTP redirects are not followed. HTTPS uses certificate validation and never downgrades to HTTP. There are no model-load, model-unload, service-control or download helper calls. The explicit configured `keep_alive` is bounded to 0–300 seconds and belongs only to the operator's exclusive runtime.

Only the exact original PDF's target/context PNGs and a fixed literal-transcription prompt enter the model request. OCR words, confidence, expected literals and oracle answers are absent. One bounded Poppler page render is cached per sequential provider instance, keyed by the computed input-byte SHA-256, original page and actual renderer profile; a different document/page/renderer evicts it. No large render is persisted to PostgreSQL. Target/context crops retain requested and actual pixel-aligned upper-left PDF-point coordinates, dimensions and PNG hashes. Context must contain the target. Existing OCR geometry restrictions still apply.

Bounds are 8 MiB input, 2,000 pages, the existing 20-million-pixel/16-MiB full-page render envelope, and at most 2 million pixels/1 MiB per emitted crop. One deadline of at most 90 seconds covers rendering, version/model checks, connect/TLS, upload and response reads; a watchdog interrupts only the owned socket, including continuously trickled headers and HTTP/1.0 close-delimited ownership after headers. The request asks for 256 output tokens and retains at most 4 KiB of raw response bytes. Oversized or interrupted responses retain a bounded prefix with its captured byte count/hash and explicit `bounded_prefix` scope; its hash is not represented as a full-response hash. Invalid UTF-8 bytes survive as bounded base64 only in `issues`, with encoding, byte count, exact hash and capture scope; `raw_response` remains a UTF-8 string. Refusal, malformed or markdown-wrapped literal JSON, truncated output, a foreign model response, HTTP failure and exhausted bounds remain explicit unresolved/unavailable results. Parsing accepts only the exact expected transcript object; it does not strip markdown, correct digits or normalize literal whitespace. Results contain no approval boolean.

The retained scan fixture is `tests/fixtures/collectors/scanned_official_act.pdf`, SHA-256 `05a7558ef246bf8058a9c098f7e188f53e325d0ecec2dffd41b3645fbd6a9001`. Expected strings and synthetic runtime/model pins are confined to tests. The HTTP server is a local I/O-boundary stub, not a Qwen simulator or an accuracy oracle.

Actual command, run from the repository root:

```sh
docker run --rm --pull never --network none --read-only --cpus 1 --memory 512m --pids-limit 80 \
  --tmpfs /tmp:size=64m --cap-drop ALL --security-opt no-new-privileges \
  --mount type=bind,src=/Users/bruno/projects/dentro,dst=/repo,readonly --workdir /repo \
  -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/repo --entrypoint python \
  sha256:5d403422ca9aa52026eb2777d8ae5a1eb5a549cdfb6ecf59a5ab83fbb6c88550 \
  -B -m unittest rebuild.native.test_pixel_vision -v
```

Actual result:

```text
Ran 14 tests in 9.238s

OK
```

Coverage includes actual scan rendering and both PNG hashes, compatibility with the orchestration owner's frozen profile/payload validator, exact raw-response retention and whitespace, unreadable refusal, runtime/model mismatches before inference, HTTP busy, malformed/truncated/oversized/invalid-UTF-8 responses, invalid source/page/crop/endpoint/configuration, one shared deadline through blocked upload, trickled headers and a delayed HTTP/1.0 body, zero HTTP calls without admission, and physical render reuse/eviction observed at the real child-process boundary. Review found and corrected the response socket being detached from the connection after HTTP/1.0 headers; the final suite reproduces that case and retains the partial body. An initial test used a full A4 crop below its original 4-million-pixel cap; the selective crop envelope was tightened to 2 million pixels and the final suite passed.

Strongest alternative considered: reuse the legacy vision client and its model-reported uncertainty flag. Rejected because this boundary must preserve independently generated literal evidence without treating a model's self-assessment or OCR confidence as proof.

Actual Qwen execution remains unverified. No iaia model inference was performed, and existing running/stopped services were unchanged. This preparation does not close verified scan text, mixed pages, split headers, facts or the parent D3 gate.

The single follow-up read-only iaia readiness snapshot at `2026-11-17T14:33:23Z` reported an 88°C CPU package/hottest core, `MemAvailable=43905464 kB`, CPU pressure `some avg10=47.46 avg60=48.58`, and the previously identified BH Maps process using 11,114/7,674 MiB across its two GPUs. The proposed CPU-trial conditions of temperature below 75°C and pressure below 10 were not met. No trial was launched and no repeated polling was performed.
