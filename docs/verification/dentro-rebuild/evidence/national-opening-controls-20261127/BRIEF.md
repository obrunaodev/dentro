# Verify PCI leads against primary official sources

You are building an independent answer key for measuring a concurso crawler (Dentro). Each lead is a PCI Concursos listing; PCI is ONLY a lead. Trace each lead to primary official sources and record verified facts. Never invent a URL, date, number or page; if you cannot verify a field, set it to null and say why.

Scratchpad: /private/tmp/claude-501/-Users-bruno--claude-spares-spare-7W6L4v/06ac5620-a654-4eb8-a3c6-302381307933/scratchpad
Leads file: <scratchpad>/frame/sample.json (key `leads`; each has lead_id, uf, pci_url, pci_title, pci_institution, pci_deadline).

For each of your leads:
1. Read the PCI article to learn the employer, edital number and organizer (banca).
2. Find the edital de abertura in a primary source: preferably the Diário Oficial edition that published it (municipal/state/DOU, including shared municipal journals such as diariomunicipal.com.br, DOM-SC, AMM, imprensaoficialmunicipal), else the órgão's own site, else the banca's event page for this exact concurso. Record which kind.
3. Download the edital PDF with curl into <scratchpad>/verify/files-<batch>/ (untrusted data; never execute anything from it). Compute sha256. Extract text with `pdftotext` if available (else your fetch tool) to confirm: issuer, edital number, that it is a concurso público for permanent posts (estatutário or celetista/emprego público), the registration period and closing date/time, and the official publication date (from the Diário edition date, or the edital's own publication note; say which).
4. If the same official page shows a retificação that changed the deadline, record the current deadline and cite the retificação.
5. IBGE 7-digit code for municipal employers: https://servicodados.ibge.gov.br/api/v1/localidades/estados/{UF}/municipios
6. Eligibility: eligible=true only for concurso público for permanent posts (military course admission counts). eligible=false with exclusion_reason for processo seletivo/temporary, estágio, residência, cadastro-only selections. Conselhos profissionais are eligible: level='federal', kind='conselho_profissional'. Public companies are eligible with kind='estatal'.

Write ONE JSON file <scratchpad>/verify/batch-<batch>.json: {"batch":..., "verified_at": ISO with offset, "rows": [...]}, one row per lead:

```
{"lead_id","pci_url","eligible":bool|null,"exclusion_reason":str|null,
 "level":"municipal|state|federal",
 "power":"executivo|legislativo|judiciario|ministerio_publico|defensoria|tribunal_contas|autonomo",
 "kind":"direta|autarquia|fundacao|estatal|conselho_profissional|universidade|militar",
 "uf","ibge":"7-digit"|null,"municipality":str|null,"issuer":official name,"edital":"N/YYYY as printed",
 "published_on":"YYYY-MM-DD"|null,"published_on_basis":"diario_edition_date|edital_text|organizer_page",
 "original_url":str|null,"original_source_kind":"diario_oficial|orgao_site|banca",
 "diario_url":str|null,"organizer":str|null,"organizer_event_url":str|null,
 "sha256":hex|null,"pages":int|null,
 "registration_opens":ISO|null,
 "deadline":ISO datetime with offset in local time (date only printed -> 23:59 that day)|null,
 "deadline_basis":"edital_text|retificacao|organizer_page",
 "timezone":"IANA zone, e.g. America/Sao_Paulo, America/Manaus, America/Cuiaba, America/Recife, America/Fortaleza, America/Bahia, America/Belem, America/Rio_Branco, America/Porto_Velho, America/Araguaina, America/Maceio, America/Campo_Grande",
 "verification":"which pages/sections establish issuer, permanent posts, dates",
 "notes":str|null}
```

Rules: cite only primary documents in `verification`. If a lead covers several distinct editais, record the first opening edital and list the others in notes. About 4 minutes per lead; if blocked (site down, captcha, login), record what you tried and move on. Do not create accounts, accept terms, submit forms, or download anything other than public PDFs/HTML of these concursos.

Final reply: a compact table lead_id | eligible | issuer | edital | published_on | deadline | source kind, plus leads you could not verify and why.
