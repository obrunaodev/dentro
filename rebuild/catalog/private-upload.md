# Private PDF upload candidate

The browser uses the same origin and account cookie as the catalog. Create and write requests also require the account CSRF token. The browser sends the expected SHA-256 digest and byte count with the manifest before streaming the PDF. The VPS holds only the upload metadata, quota record and transfer receipts. Iaia holds the PDF and its page text.

| Request | Result |
| --- | --- |
| `GET /api/private/uploads` | Current owner's `uploads` array |
| `POST /api/private/uploads` | Upload summary for the owner-scoped `request_id`, `filename`, `byte_count` and `sha256` |
| `PUT /api/private/uploads/{id}/content` | Upload summary after a complete `application/pdf` body |
| `GET /api/private/uploads/{id}/content` | Verified PDF attachment when current authorization and readiness pass |
| `DELETE /api/private/uploads/{id}` | `204` when access is closed and cleanup can proceed |

Each summary gives `id`, `filename`, `byte_count` and a `status` of `pending`, `processing`, `ready` or `failed`. An interrupted transfer can retry its same ID and exact bytes. A manifest already queued for processing keeps its original command and quota reservation across retries. An invalid or encrypted PDF fails with no retained quota. An upload left pending reserves quota until it is withdrawn or account authorization is revoked.

## Isolated services

Apply the checked-in migrations independently against app and iaia PostgreSQL. Start the VPS catalog API with `ENABLE_PRIVATE_UPLOADS=1` and start `rebuild.catalog.private_iaia_api:app` from the iaia image in a separate service with the iaia database and storage identity. Leave the VPS with only its app database login. Keep the iaia gateway off the browser network. Route the machine endpoints over the private service network. Allow up to 25 MiB on the browser upload path and reserve temporary filesystem space for concurrent uploads and downloads. [VPS image](Dockerfile) · [iaia image](iaia.Dockerfile) · [VPS API](api.py) · [Iaia API](private_iaia_api.py)

| Configuration | Scope |
| --- | --- |
| `PRIVATE_TRANSFER_PEER` | Opposite API origin. HTTPS verifies the peer certificate and hostname. Loopback HTTP is available only in local mode. |
| `PRIVATE_TRANSFER_CA_FILE` | Optional CA file for the private TLS endpoints |
| `PRIVATE_TRANSFER_CREDENTIAL_DIR` | Absolute secret-directory mount with independent `epoch` and lowercase 32-byte hexadecimal `key` entries per purpose |
| `PRIVATE_UPLOAD_ACTIVE_JOBS`, `PRIVATE_UPLOAD_RETAINED_BYTES`, `PRIVATE_UPLOAD_REQUEST_IDS`, `PRIVATE_UPLOAD_UNISSUED_SECONDS` | Explicit VPS quota policy |
| `PRIVATE_UPLOAD_STORAGE_FILE` | Iaia-only JSON with a private `address`, `port`, `bucket` and its `credential` containing `accessKey` and `secretKey` |

The transfer directory uses `vps-command.json`, `iaia-event.json`, `iaia-reply.json`, `vps-reply.json`, `proof-challenge.json`, `proof-decision.json`, `upload-preflight.json`, `vps-gateway.json` and `iaia-gateway.json` on both services. Keep `upload-origin.json` on the VPS. Mount the public catalog transfer credential separately. Give the gateway a dedicated private bucket whose credentials lack access to the official bucket. Gateway storage keys include the owner namespace and an independent opaque quarantine key. [Machine transport](../accounts/private_transport.py) · [Storage gateway](../accounts/private_gateway.py)

Each service retries its durable work as part of its enabled runtime. Private ready and failure messages share the iaia event lane with the public catalog. The private and catalog senders each pause at a head record for the other sender, so operators must keep the applicable sender running. The VPS accepts readiness only for the exact active object and original staged command. Each source read and download obtains a fresh VPS decision, and the worker rechecks before committing the result. The gateway serves PDF attachments through the VPS after matching storage bytes to the saved digest. [Ordered delivery](../accounts/private_delivery.py) · [Worker](../accounts/private_worker.py)

The candidate extracts native PDF text into private page records with a generated search representation. Scanned pages can have no extracted text. OCR, image upload, citation retrieval, remote account erasure receipts and restore fencing require their own delivery milestones. Browser deletion closes access before retryable removal of the private S3 object and derived page records. Account revocation and the local erasure fence trigger the same cleanup for that owner's browser uploads. Quota releases after the VPS verifies the signed purge confirmation. [Authority design](../../docs/specs/dentro-rebuild/data-ownership.md)
