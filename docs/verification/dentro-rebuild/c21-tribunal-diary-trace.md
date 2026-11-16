# C2.1 · Tribunal directory to Diário trace

**Result:** one single-worker-verified administrative publication trace for the Federal Regional Court of the 6th Region (TRF6). Independent Astra review is pending. This verifies one act and one publication issue only. It does not establish reader coverage, a continuous date range, a complete tribunal directory, or C2.2’s shared municipal publisher.

## Trace and finding

1. The accepted C1.3 directory reconciliation identifies the CNJ federal regional court directory as a scoped official source and identifies TRF6 there. Its retained TRF6 profile has CNJ profile identifier `193802` ([C1.3 evidence](c13-directory-reconciliation.md)). The fresh capture on 16 November 2026 also shows the TRF6 row and links to the profile.
2. The CNJ TRF6 profile links to `https://portal.trf6.jus.br/`, the tribunal’s official portal. The portal’s **Publicações** page separates **Atos Administrativos** (including **Editais**) from **Atos Judiciais DJEN** and **Editais Judiciais**.
3. The tribunal’s **Editais** listing contains **Edital Presi n. 14, de 30 de julho de 2025**, dated 31 July 2025, and describes it as the homologation of the first TRF6 public competition for reserve-list positions for Judicial Analyst and Judicial Technician. Its linked TRF repository record is `https://portal.trf1.jus.br/dspace/handle/123/396355`.
4. That record’s bibliographic citation states: **Diário Oficial da União, 31 jul. 2025. Seção 3, p. 212.** The record identifies the act as Edital 14 and links its PDF. I fetched the cited primary issue page directly from the official DOU research host. The PDF is 196,335 bytes (SHA-256 `120aba06f79735b4faf114d0122041aeb86f8ead7755a064d53b65e943a7f0f3`). Text extracted from that exact PDF contains the heading **“EDITAL Nº 14 TRF DA 6ª REGIÃO, DE 30 DE JULHO DE 2025”** and the text that the President of TRF6 makes the final result homologated. This ties the act identifier and issuing authority to the cited date, section and page.

### Authority boundary

This is an **administrative act**: the tribunal lists it under its administrative edital materials, and it is issued by the TRF6 President. The publication proof is the cited **Diário Oficial da União**, Seção 3, page 212. The TRF6 Publicações page separately routes **Atos Judiciais** to DJEN (`https://comunica.pje.jus.br/consulta?siglaTribunal=TRF6`). That judicial route is not the publication proof used for this administrative act. The linked TRF1 DSpace repository record is a bibliographic/document record for a TRF6 act; its metadata points to the DOU issue, while the DOU PDF itself is the primary publication evidence.

## Saved evidence

Exact source response bytes, capture metadata, the cited DOU PDF, extracted PDF text, and a SHA-256 manifest are under [`evidence/c21-tribunal-diary-trace/`](evidence/c21-tribunal-diary-trace/). The manifest covers the saved source material. Principal URLs:

- CNJ directory: `https://www.cnj.jus.br/poder-judiciario/tribunais/`
- CNJ TRF6 profile: `https://www.cnj.jus.br/poder-judiciario/tribunais/tribunal-regional-federal-da-6a-regiao-trf6/`
- TRF6 Publicações: `https://portal.trf6.jus.br/institucional/publicacoes/`
- TRF6 administrative editais: `https://portal.trf6.jus.br/institucional/publicacoes/editais/`
- TRF6 linked DSpace record: `https://portal.trf1.jus.br/dspace/handle/123/396355`
- DOU issue page: `https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess&data=31%2F07%2F2025&jornal=530&pagina=212`

## Verification boundary and handoff

The bounded single-worker check succeeded: the captured tribunal listing linked the identified act, the linked repository metadata gave an exact Diário date/section/page, and the primary DOU PDF at that page contains the act number, date, tribunal and homologation text. The inspected pages were retrieved on 16 November 2026; the one proven publication is dated 31 July 2025. No independent reviewer has accepted this trace. No broader acquisition reader, pagination, issue archive, completeness, or date-range behavior was implemented or qualified here. C2.2’s shared municipal publisher trace remains outstanding. No application code, database, service, or test suite was changed or run for this trace.

**Strongest alternative considered:** use a judicial notice linked to DJEN. Rejected because the selected competition homologation is an administrative act, and TRF6 explicitly separates its administrative edital route from judicial DJEN publications.
