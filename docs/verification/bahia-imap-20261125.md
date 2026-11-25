# Bahia municipal Diário coverage through IMAP

The November 25 production audit found 834 municipal scopes and four state scopes with no registered Diário. The date-only run checked the municipal inventory for November 20–24, 2026. It used the registered geographic and institutional directories, each verified issuer’s literal Diário link, the publisher’s dated listing and original PDF. The run used no concurso examples.

| Bahia Diário status | Before, 19:52 BRT | Preview export, 20:10 BRT | Production receipts, 20:13 BRT |
| --- | ---: | ---: | ---: |
| Current check backed by a completed receipt | 0 | 0 | 2 |
| Scheduled and awaiting a completed receipt | 0 | 102 | 100 |
| Diário to identify | 838 | 736 | 736 |

Production registered 102 routes across 97 municipalities, with 78 Executivo and 24 Legislativo scopes. Replaying the retained proof added zero rows. Eight schedules were already enabled by the routine registry sweep. The staggered enrollment added 94 schedules, and its repeat added zero. The 736 remaining gaps include 732 municipal and four state scopes. Issuer portals that could not prove their identity, missing referrals, rate limits and inaccessible originals remained unresolved. [Coverage map](http://localhost:18129/?cobertura=1)

The scanner read 232 complete editions on the qualifying dates. It retained 998 PDF pages where native text contained screening terms such as `edital`, `concurso`, `retificação` or `convocação`. The terms can occur in summaries and unrelated notices. This sweep ended at screening and certified zero individual concurso acts or contest links.

The scheduled worker completed Abaré’s November 24 issue 6703 with five PDF pages and four candidate pages. Its checkpoint receipt was `033c30c3ce7f065ff1adc0149ab9516887de90337606c8e4c8b715b9a9766381`. The Santa Inês job completed November 24 issue 5337 with two PDF pages and one candidate page. Its receipt was `da07c594337d17ed620f1b4a64770625c52069056f32ecfc788582dcc9ae07be`. [Abaré archive](https://diario.abare.ba.gov.br/homepage), [Abaré original](https://diof.io.org.br/api/diario-oficial/download/2026_11_246703000031), [Santa Inês original](https://diof.io.org.br/api/diario-oficial/download/2026_11_245337006811)

An independent legislative witness came from the Câmara de Amargosa’s own Diário link. Its November 24 issue 1731 identifies the Câmara on the original cover. [Câmara portal](https://www.camaraamargosa.ba.gov.br/), [Legislative archive](https://diario.camaraamargosa.ba.gov.br/), [Issue 1731](https://diof.io.org.br/api/diario-oficial/download/2026_11_241731000201)

The strongest alternative was to adopt the publisher’s client list as the route registry. A client entry alone leaves the issuer or power unproven. Lajedinho’s November 24 issue 786 illustrates the distinction. Its cover names the municipality and edition but gives no explicit Prefeitura or Câmara heading. The executive route remained pending. [Lajedinho archive](https://diario.lajedinho.ba.gov.br/), [Issue 786](https://diof.io.org.br/api/diario-oficial/download/2026_11_24786004531)

## Reproduction and checks

1. The blind command ran `python -Bm tools.seed_ba_imap_publishers --end 2026-11-24 --days 5 --workers 8 --evidence /path/to/bodies --output /path/to/discovery.jsonl`. It retained 834 scoped result rows and the source bodies on iaia under `/home/iaia/dentro-ba-imap.NnfI7g`. The JSONL SHA-256 is `bcd343a1715b960322021a39558ce60068ba0f9f0dd5ca4dad28f976fc614c33`.
2. The initial qualification checked the public tenant name, municipality and branch. The exact date search verified the listing count and acquired each advertised issue. The independent import replay rehashed the portal, tenant metadata, dated listing and original. It checked the municipality and power against the printed masthead before every production insert.
3. The discovery worker now attempts the IMAP reader after the ordinary municipal archive path finds no Diário. Each attempt reuses the verified issuer portal and is bounded by two explicit links, four calendar dates, 12 issues per date and 18 seconds within the existing discovery deadline. Its PostgreSQL regression exercises the normal queued claim and confirms that the sibling power receives no route.
4. The masthead audit required one named authority immediately followed by the dated issue number. The reader retained gaps for competing headings, an incorrect date, a missing or mismatched advertised supplement, and incomplete listing counts. The audit replay accepted all 102 retained covers again. The isolated PostgreSQL suite printed `Ran 28 tests in 0.632s` and `OK`. Coverage remains bounded to issues the publisher advertises for an exact date.

## DOEM referrals and dated originals

The official-portal survey yielded 20 DOEM referrals for 18 unresolved scopes, including 13 Executivo and five Legislativo. The manifest preserves the exact URL pairs, link captions and original survey digests, including three Jaguaquara references. These are discovery leads. The survey portal bodies were ephemeral. The three independently checked examples below have retained official pages, publisher listings and original PDFs.

| Scope | Issuer portal | Advertised DOEM route |
| --- | --- | --- |
| Executivo · Alagoinhas | [Prefeitura](https://www.alagoinhas.ba.gov.br/) | [Arquivo](https://www.doem.org.br/ba/alagoinhas) |
| Executivo · Caetité | [Prefeitura](https://caetite.ba.gov.br/) | [Arquivo](https://doem.org.br/ba/caetite) |
| Executivo · Campo Alegre de Lourdes | [Prefeitura](https://campoalegredelourdes.ba.gov.br/) | [Arquivo](https://doem.org.br/ba/campoalegredelourdes) |
| Executivo · Cícero Dantas | [Prefeitura](https://www.cicerodantas.ba.gov.br/) | [Arquivo](https://doem.org.br/ba/cicerodantas) |
| Executivo · Coaraci | [Prefeitura](https://coaraci.ba.gov.br/) | [Arquivo](https://doem.org.br/ba/coaraci) |
| Executivo · Cotegipe | [Prefeitura](https://cotegipe.ba.gov.br/) | [Arquivo](https://doem.org.br/ba/cotegipe) |
| Executivo · Cruz das Almas | [Prefeitura](https://www.cruzdasalmas.ba.gov.br/) | [Arquivo](https://doem.org.br/ba/cruzdasalmas) |
| Executivo · Ipiaú | [Prefeitura](https://www.ipiau.ba.gov.br/) | [Arquivo](https://doem.org.br/ba/ipiau) |
| Executivo · Ipupiara | [Prefeitura](https://ipupiara.ba.gov.br/) | [Arquivo](https://doem.org.br/ba/ipupiara) |
| Executivo · Ituaçu | [Prefeitura](https://www.ituacu.ba.gov.br/) | [Arquivo](https://doem.org.br/ba/ituacu/diarios) |
| Executivo · Jaguaquara | [Prefeitura](https://jaguaquara.ba.gov.br/) | [Arquivo](https://doem.org.br/ba/jaguaquara) |
| Executivo · Miguel Calmon | [Prefeitura](https://miguelcalmon.ba.gov.br/) | [Arquivo](https://www.doem.org.br/ba/miguelcalmon) |
| Executivo · Santa Luzia | [Prefeitura](https://www.santaluzia.ba.gov.br/) | [Arquivo](https://doem.org.br/ba/santaluzia) |
| Legislativo · Banzaê | [Câmara](https://www.banzae.ba.leg.br/) | [Arquivo anunciado](https://doem.org.br/ba/banzae/diarios) |
| Legislativo · Cristópolis | [Câmara](https://cmcristopolis.ba.gov.br/) | [Arquivo](https://doem.org.br/pl/ba/cristopolis) |
| Legislativo · Feira de Santana | [Câmara](https://www.feiradesantana.ba.leg.br/) | [Arquivo](https://doem.org.br/pl/ba/feiradesantana) |
| Legislativo · Ibicoara | [Câmara](https://camaraibicoara.ba.gov.br/) | [Arquivo](https://doem.org.br/pl/ba/ibicoara) |
| Legislativo · Itabuna | [Câmara](https://itabuna.ba.leg.br/) | [Arquivo](https://doem.org.br/pl/ba/itabuna) |

The three originals below identify the issuer on the cover and give the publication date and edition number on page 2. Alagoinhas overlaps the 18 survey scopes. Pedrão and Senhor do Bonfim were found independently.

| Issuer | Edition | Publication date | Official referral and original |
| --- | --- | --- | --- |
| Prefeitura Municipal de Alagoinhas | 5.899 | 2026-11-25 | [Prefeitura referral](https://www.alagoinhas.ba.gov.br/index.php/prefeitura-de-alagoinhas-lanca-licitacao-para-reforma-no-campo-de-futebol-do-barreiro/), [original](https://doem.org.br/ba/alagoinhas/arquivos/download/c8c7d4d41c9eb8d37785fba902a4480f/aed06ae2c448ad55ef3f2debc256fdfd.pdf) |
| Câmara Municipal de Pedrão | 327 | 2026-11-25 | [Câmara Diário](https://camarapedrao.ba.gov.br/diario-oficial), [dated archive](https://doem.org.br/pl/ba/pedrao/diarios), [original](https://doem.org.br/pl/ba/pedrao/arquivos/download/1da058898de14eb361006b5d1df034bb/a9c3e3e10996bdeb804675cf1fbeb2b8.pdf) |
| Prefeitura Municipal de Senhor do Bonfim | 6.696 | 2026-11-24 | [Prefeitura open data](https://acessoainformacao.senhordobonfim.ba.gov.br/dados-abertos?conjunto=diarios-oficiais), [original](https://doem.org.br/ba/senhordobonfim/arquivos/download/e2ec92dec13bfbb57493ebe93705e3f6/c7c0ff70659bab4800585fde160ebdc0.pdf) |

The manifest and source bytes are retained on iaia at `/home/iaia/dentro-ba-doem-20261125/manifest.json` and its sibling `evidence/` directory. The manifest SHA-256 is `61d299a292d9125bd271ee24a1ee8777d97ca076d3ff3ae3d94d2b4be526cd90`. `sha256sum -c SHA256SUMS` verified the manifest and all 11 evidence files. The DOEM follow-up made zero registry or scheduling changes.

Unattended collection needs to verify each issuer’s referral and power, then follow the advertised `/diarios/YYYY/M` archive and collect all rows for the exact publication date. Each `/diarios/previsualizar/{id}` viewer advertises an original download bound to the same tenant. The documented Senhor do Bonfim JSON endpoint also accepts `GET` with `Accept: application/json`, `data_publicacao=2026-11-24`, `page=1` and `per_page=15`. Its live response returned three rows on one page. Verify the dates and pagination before following each `arquivo_url`. The sampled covers are image-only, so unattended verification needs cover recognition for issuer and power, and native text on page 2 for date and edition number. An unverified issuer, incomplete listing or missing advertised original leaves a coverage gap. [Senhor do Bonfim exact-date response](https://lai.acessoinformacao.com.br/entidades/ba/senhordobonfim/dados-abertos/diarios-oficiais?data_publicacao=2026-11-24&page=1&per_page=15)
