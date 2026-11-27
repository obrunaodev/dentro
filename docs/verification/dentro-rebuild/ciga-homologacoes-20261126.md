# CIGA homologações in Histórico

On November 26, 2026, the stable preview moved eight existing concursos from the current list to Histórico. Chromium found each contest ID once and displayed **Homologado** on its detail page. The current list went from 69 to 61, Histórico went from 10 to 18, and the catalog kept 79 unique concursos. All existing timeline sources remained accessible. Ituporanga 004/2026 stayed current because its homologação covers only part of the opening. [Stable Histórico](http://localhost:18129/?abrangencia=brasil&area=todas&encerrados=1) · [Browser, source and signed-delivery receipts](evidence/ciga-homologacoes-20261126.json)

| Câmara | Opening | Official evidence used for the status |
| --- | --- | --- |
| Guatambu | 01/2024 | [Final homologação](https://diariomunicipal.sc.gov.br/atos/5974264) |
| Imbituba | 001/2025 | [Signed final classification](https://diariomunicipal.sc.gov.br/atos/7561258) and [Portaria CMI 141/2025](https://diariomunicipal.sc.gov.br/atos/7628663) |
| Itapema | 001/2023 | [General homologação covering all five opening roles](https://diariomunicipal.sc.gov.br/atos/5384792) |
| Monte Castelo | 01/2024 | [Opening naming the organizer](https://diariomunicipal.sc.gov.br/atos/6528736), [organizer event](https://portal.sctreinamentos.selecao.site/edital/ver/698) and [signed final result for all three roles](https://sctreinamentos.selecao.site/arquivo.php?file=edital/1/698/cab3dc821ac4d036dbab28fa802b2151.pdf) |
| São Joaquim | 01/2025 | [General homologação](https://diariomunicipal.sc.gov.br/atos/7098241) |
| São Joaquim | 01/2026 | [Portaria 58/2026](https://diariomunicipal.sc.gov.br/atos/8907388) |
| Urussanga | 001/2023 | [Homologação of the final result](https://diariomunicipal.sc.gov.br/atos/5130499) |
| Balneário Rincão | 001/2026 | [Definitive result covering both advertised roles](https://diariomunicipal.sc.gov.br/atos/8924077) |

Imbituba advertised one role, Contador. On September 5 the president made the final classification official, including both the ampla concorrência and PcD lists. On October 2 the president expressly referred to the homologação of the final result of the same edital. The September document supports the signed status revision. The later Portaria independently corroborates that conclusion.

## What changed

The Diário reader can attach a verified homologação to an existing publication. It checks the opening, issuer, scope and retained bytes. An operative declaration or a formally approved result covering the complete opening can close the concurso. A partial ranking, registration approval, or separate PcD classification cannot establish whole-concurso closure on its own. For a retained organizer event, Dentro also verifies the path from the opening to the event, the dated attachment row, the original PDF and the municipal signature. These readers cover the evidenced municipal document formats. Other formats still need adequate official evidence.

Updating the current database status directly would have left the signed history inconsistent on replay. Instead, iaia emitted one signed revision per concurso. The stable receiver acknowledged sequences 644 through 651. Six contests gained their original closing publication. São Joaquim 01/2026 and Balneário Rincão already had theirs, so their existing timelines gained no entries.

## Verification

- The blind November 9–22 replay checked 1,099 retained publisher originals. Three publisher IDs represented two distinct homologating documents. The other results came from earlier official archives or the organizer event.
- The retrospective reader assessed 82 receipts. Ten qualified, including republications, and 72 produced no whole-concurso finding. Repeating all ten reused the signed revisions. A second replay of the organizer PDF reused revision 3, sequence 651.
- The deployed daily intake reproduced 53 previously delivered receipts. The isolated PostgreSQL and native-PDF regression run reported `Ran 50 tests in 3.388s` and `OK`.
- Chrome downloaded all eight originals from Dentro and verified their SHA-256 hashes. The reader displayed searchable text for seven XHTML documents and all three pages of the organizer PDF, for a total of ten indexed pages.
