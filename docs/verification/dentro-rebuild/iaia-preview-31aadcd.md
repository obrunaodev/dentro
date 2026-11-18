# Iaia preview of revision 31aadcd

The signed-in application path and current catalog code were built from the tracked snapshot `31aadcdea40dad223345f6b71fa0dff9977ef46a`. GitHub confirmed that exact revision on `codex/fiscal-layout-ocr-fallbacks`. Both release image labels contain the full revision. The amd64 deployment used the existing iaia runtime image `sha256:b12fd8c7ca08904c3ea929530f405dde434aa969dac1236b3bdbbfa921f024e2`, with FastAPI 0.162.0, Uvicorn 0.54.0 and psycopg 3.3.6 verified before build. TypeScript and Vite built against the installed lockfile versions.

The `dentro-rebuild-preview-31aadcd` Compose project on iaia serves `127.0.0.1:18126`. An SSH forward makes that same address reachable on the Mac. The preview databases belong to two separate projects with fresh role-specific secrets and no published ports. The API joins only its own application and VPS database networks. Legacy routing and private data migration remain outside this deployment.

SQL migration first passed for both new databases after running the migration client as the owner of its mode-0600 secret. The initial client identity had no read permission on that secret. The host and forwarded URL both returned `{"status":"ready","database":"postgresql"}`. The forwarded public path `/transfer/v2/catalog` returned HTTP 404. The actual in-app browser rendered the login form, “Catálogo sincronizado · demonstração” and “Nenhum registro disponível.” No contest or account fixtures were added.

| Check | Result |
| --- | --- |
| App migrations | `PASS: app migrations applied=21 total=21` then `PASS: app migrations applied=0 total=21` |
| Iaia migrations | `PASS: iaia migrations applied=91 total=91` then `PASS: iaia migrations applied=0 total=91` |
| Preview API image | `sha256:4072899f0311b64c1d842f2b886bfcff06506ca0d2711ecbadbebfb76d20919f` |
| Preview web image | `sha256:a0f238a97d0febc44a7c663f37bf016421f29a7fe28acc13aee1905f98e04ab4` |
| Protected runtime check | `PASS: six protected runtime IDs, PIDs and start times match` |

The alternatives were a side-by-side preview and a live traffic switch. The preview makes the requested revision reachable while keeping the legacy data and traffic independent. The live switch still needs the browser workflow and restore gates.
