# C4.2 · JavaScript-only source to one official attachment

**Status:** implemented and verified on isolated iaia `review20261116b`; independent acceptance and deployment remain pending. The operator CLI qualifies one historical opening attachment through a bounded, reviewed script/public-API reader. There is no browser interface. Neither JavaScript execution nor browser rendering was performed or claimed.

## Actual source and deterministic path

C4.2 reuses the nine unchanged official captures retained by [C4.1](c41-event-route.md), observed on 16 November 2026 at 23:08 UTC. This card made no fresh HTTP capture. The original [manifest](evidence/c41-event-route/manifest.json), policy and raw bodies remain unchanged; its manifest SHA-256 is `97162453236872f889d2f3a8463e8073a7ef167832b94b911f42d1129768676f`.

The [TRF6 event page](https://www.cebraspe.org.br/concursos/trf6_24) has **zero anchor links** in its retained initial HTML. It references the retained application bundle, which constructs the public event API and attachment links. The reader establishes the following correspondence from that exact bundle:

1. Its basename `/concursos/` and router `path:"/:identificador",component:L` bind the page's actual path to `trf6_24`.
2. Within component `L`, `"".concat(b.eventoURL,"/").concat(this.props.match.params.identificador)` derives the exact [public API URL](https://apis.cebraspe.org.br/cebraspe/eventos/trf6_24) from the bundle's literal configuration.
3. That component assigns the response to `eventoDetalhe`, reads that state, and passes `e.arquivosEdital`, the route parameter and `e.eventoTipo` into attachment component `I`; `I` maps those items into its `renderLink` method.
4. The response identifies `eventoURL=TRF6_24`, `eventoTipo=concursos` and exactly one opening filename `ED_1_TRF6_24_ABERTURA.PDF`. Its `isGuid=false` and `tipoExtensaoArquivo=_pdf` select the reviewed ordinary-file branch, excluding the GUID, legacy HTTP and vestibulares branches.
5. That branch's actual concat expression derives the exact [official opening PDF](https://cdn.cebraspe.org.br/concursos/trf6_24/arquivos/ED_1_TRF6_24_ABERTURA.PDF). The acquired PDF's native first page independently matches the issuer **Tribunal Regional Federal da 6ª Região**, first-concurso scope, **edital 1**, and act date **10 October 2024**, already matched to the institution and DOU opening documents in C4.1.

The API lists **24** edital attachments; this JS-only qualification covers **one**. The PDF is **899,514 bytes**, digest `1cd8d694cd99fcb5099033d4440127dc482c5669927dd2c7e70ea839291fcecc`. Its other pages are outside this card's native-page qualification. C4.1's separate homologation date discrepancy remains disclosed and unqualified.

## Supported reader and persisted result

All source names, field mappings, exact wiring fragments, expected branch values and expressions reside in [the C4.2 policy](../../../rebuild/events/trf6_javascript_policy.json). The shared implementation has no institution or banca dispatch. It evaluates only a JSON string base followed by `.concat` calls with literal strings or explicitly bound dotted names; it does not evaluate arbitrary JavaScript, method calls or expressions.

Both the reviewed initial HTML digest and bundle digest are pinned. A changed shell, inert script decoy, changed component/branch or disconnected copied fragment cannot inherit this qualification. Config, event and file sections must each be unique and at most 16,000 characters; required fragments must occur once within their reviewed scope. Expressions are capped at 1,000 characters and derived URLs at 2,048. The existing source limits remain: 16 configured sources, 3 MiB per body, 24 MiB total, 150 seconds total, and four URL hops, with reviewed HTTPS destinations and public DNS pinning. A changed build requires a newly reviewed policy; this is not a universal JS reader.

The normal import recomputes C4.1 authority/identity edges and the new JS attachment proof before using the existing atomic event-check/origin transaction. No migration or dependency was added. The result is stored in `dentro_iaia_event_route_check`, under route key `trf6-servidores-2024-js-attachment`, with digest-linked origins in `dentro_iaia_event_route_source`. Its report exposes `qualification_kind=javascript_attachment`, `method=bounded_script_public_api`, `browser_rendered=false`, `javascript_executed=false`, the exact source/attachment digests, scoped script receipts and explicit limits. The operator handles unsupported changes through a new reviewed policy; failed acquisition remains an unresolved gap and preserves historical evidence.

The event remains `historical_closed`, with `active_admission=false`. No active catalog item, continuous archive range, full attachment set, rendered-browser behavior or C4.3 nationwide denominator is qualified.

## Verification

The following commands used the existing B11 candidate and its owner-only secret file; no live service, shared GPU runtime or remote host was changed.

**Execution deviation:** despite the requested one-agent limit, one read-only helper inspected the retained bundle and reviewed the bounded parser. It changed no implementation files or services and has finished; the implementation and tests remained with the assigned worker. Independent acceptance is still pending with the delivery owner.

```text
python3 -m rebuild.events.run verify --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b
```

[Retained output](evidence/c42-javascript-attachment/tests.txt):

```text
Ran 22 tests in 104.295s

OK
```

These include the nine C4.1 tests and thirteen C4.2 tests: actual official-byte replay; bounded concat grammar; script/API and script/attachment mismatches; disconnected decoys; changed or inert HTML script references; wrong event, issuer and act date; unsupported file branches; missing/duplicate attachment listings; foreign and same-host wrong-event origins; acquisition gaps; real PostgreSQL replay/latest-failure behavior; and a late SQL failure rolling back check, origins and a new raw body.

The subsequent normal CLI commands executed the final code path:

```text
python3 -m rebuild.events.run --policy rebuild/events/trf6_javascript_policy.json --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b import
python3 -m rebuild.events.run --policy rebuild/events/trf6_javascript_policy.json --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b import
python3 -m rebuild.events.run --policy rebuild/events/trf6_javascript_policy.json --password-file /tmp/dentro-b11-review20261116-2/iaia/app_password --instance review20261116b report
```

[First import](evidence/c42-javascript-attachment/import.json), [replay](evidence/c42-javascript-attachment/replay.json) and [report](evidence/c42-javascript-attachment/report.json) all returned `state=qualified`, nine origins, one qualified attachment, and check `02cbbaa13c365e19d73e45b63fa37d3b4fb97aeb12e2934e2aa0ce48249e799d`. Replay creates no duplicate check or origins. The existing optional `fontTools` warning from DOU native parsing is retained in the import/replay stderr receipts; the native identity assertions passed without adding it.

**Strongest alternative considered:** run a headless browser to obtain rendered attachment links. Rejected for this source because its shipped, reviewed bundle provides a deterministic public API and exact attachment construction; the bounded reader verifies that correspondence directly and explicitly leaves browser rendering unverified.
