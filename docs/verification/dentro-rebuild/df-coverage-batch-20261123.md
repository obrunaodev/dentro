# DF coverage batch · November 16–22, 2026

The blind run on iaia supplied official roots and a calendar window. Contest names, act numbers and PDF URLs were absent from the discovery inputs. Production databases were queried read-only after discovery.

| Power or institution | Official route and date evidence | Catalog result |
| --- | --- | --- |
| DF Executivo | SINJ/DODF found normal editions 212–215 on Nov 16–19 and extra edition 129 on Nov 19. The complete index returned no editions on Nov 20–22. All five PDFs matched their covers. | 148 page leads. The signed authorization reader yielded zero new authorizations. The batch identified follow-up acts that were absent from the stable catalog. |
| CLDF | The chamber archive yields regular editions 239–242, a Nov 16 supplement and extraordinary edition 243 on Nov 19. Dates and issue numbers matched all six covers. Nov 20–22 lack explicit no-edition proof. | The reader yielded two page leads. The procurement lead was excluded, and no qualifying concurso act was established. |
| TCDF | The primary DOE endpoint failed certificate validation on iaia. The official SINJ archive advertised three sole edition PDFs. Issues 169 and 170 matched their covers. Issue 168 lists Nov 17 in the index and Nov 16 on the cover. | Issue 168 was withheld for the date conflict. The two page leads from issue 170 were not qualified for signed admission. |
| TJDFT | The tribunal names its Diário Administrativo for administrative publications, and its concursos page also directs candidates to the DOU. The generic reader could not qualify the JavaScript archive. | Date and act coverage remain unverified. Track the institution through federal judicial sources for DF, separately from DODF. |
| MPDFT | The official electronic archive linked issues 3.248–3.251 for Nov 16–19 and all four issue headers matched. Its own publication rules identify DOU Section III for editais. | The internal archive check does not establish public recruitment coverage. DOU and MPDFT concurso-route reconciliation remain open. |

Confirmed examples of the DODF follow-up gap, selected after the blind run:

- DODF 212, p. 3, the act revoking the temporary suspension of the Planejamento Urbano e Infraestrutura concurso. DODF 212, p. 51, Edital 45/2026 for Auditor de Controle Interno. [Official edition](https://www.sinj.df.gov.br/sinj/BaixarArquivoDiario.aspx?id_file=053cae72-26ab-3e40-8489-ef030f9f2db2)
- DODF 213, p. 56, Edital 13 for PCDF Delegado. DODF 214, p. 68, Edital 123/2026 with provisional medical results for the PMDF officer concurso. [DODF 213](https://www.sinj.df.gov.br/sinj/BaixarArquivoDiario.aspx?id_file=60d7ac54-16fd-3bd8-b458-face361551f2) · [DODF 214](https://www.sinj.df.gov.br/sinj/BaixarArquivoDiario.aspx?id_file=ffe22849-81c6-3d49-afa1-11c3f3aa05c3)

The stable catalog returned zero DF acts dated within the audit window. A separate positive control rediscovered Metrô-DF Portaria 690/2026 from the official September 15 root and matched its exact act ID once at localhost:18129. The same API returned SEDES/DF Edital 01/2026 once with its Quadrix assignment. These controls demonstrate existing delivery, outside the audit window.

The scope guard shares the IBGE-based territorial exceptions across onboarding and source history. Municipal judiciary and municipality-level Brasília/Fernando de Noronha are inapplicable. The general DODF route now qualifies the DF executive batch, while CLDF and TCDF have independent date checks. The code changes were tested in isolated containers. No runtime deployment, service restart or live queue or catalog changes were made.

Official roots: [SINJ publication index](https://www.sinj.df.gov.br/sinj/PesquisarDiretorioDiario.aspx), [CLDF Diário](https://www.cl.df.gov.br/diario-da-camara-legislativa), [TCDF DOE](https://doe.tc.df.gov.br/), [TJDFT publication guidance](https://www.tjdft.jus.br/institucional/imprensa/noticias/2025/agosto/atos-administrativos-serao-publicados-exclusivamente-no-novo-diario-administrativo-a-partir-de-23-9), [MPDFT dated archive](https://www.mpdft.mp.br/arquivos_diario_eletronico/indice/).
