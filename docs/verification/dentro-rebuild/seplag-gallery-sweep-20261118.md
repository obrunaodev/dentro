# SEPLAG gallery sweep · November 18, 2026

The blind run started from the approved Minas Gerais government directory with a November 9–17, 2026 observation window. It followed the listed SEPLAG site to `Concursos Públicos` and derived 88 numbered edital leads from the retained index. The window bounds the observation and supplies the cutoff year for edital captions. The galleries themselves contain records from 2008 through 2026. [Government directory](https://www.mg.gov.br/estrutura-governamental) · [SEPLAG contest index](https://www.mg.gov.br/planejamento/pagina/gestao-de-pessoas/recrutamento-e-selecao/concursos-publicos)

| Result | Count |
| --- | ---: |
| Galleries enumerated and independently replayed | 88 |
| Galleries spanning multiple pages | 45 |
| Distinct gallery page URLs | 299 |
| Distinct document rows | 2,487 |
| Distinct official PDF links | 2,440 |
| Galleries with terminal captions requiring the original act | 5 |
| Authenticated acts | 0 |
| Contests with verified current activity | 0 |

The first pass recorded 23 pagination scope gaps and two HTTP 500 failures. The portal serializes a scalar category as a one-element array in its pagination links. The reader now checks that exact equivalence, verifies the filter echoed by each page and recovers broken legacy searches through the official form. The second pass replayed successful first responses and resolved all 25 galleries while preserving both checkpoint attempts. The combined roster and gallery ledger held 336 request receipts for 310 distinct HTTP attempts and 310 distinct URLs. A final invocation wrote zero new checkpoints.

Twenty-eight captions referenced 2026 editais and 60 referenced earlier years. The gallery combines published editais with later documents and provides no qualified current status. SEPLAG also describes exclusions from its index, including state-owned companies, Polícia Civil, Polícia Militar and Corpo de Bombeiros. Those institutions and contests omitted from the index still require their own sources. [SEPLAG contest index](https://www.mg.gov.br/planejamento/pagina/gestao-de-pessoas/recrutamento-e-selecao/concursos-publicos)

The isolated Iaia test suite printed `Ran 27 tests in 0.168s` and `OK`. The independent replay used each retained request body and verified the original directory navigation, roster identity, gallery filters, pagination and exact document links. The private evidence directory on Iaia is `/home/iaia/dentro-mg-gallery.kinJ36bB/evidence`.

| Retained artifact | SHA-256 |
| --- | --- |
| Roster checkpoint export | `8e243d6cb1417c070d31b7c113194ff79dfd1447f72f7877696825457cc0f6cb` |
| Gallery checkpoint export | `d18a4fa15cdb4dec58d3cfa02bdf62a33eb9bfa9156b5791f5a96a00b93b134e` |
| Independent replay result | `7a1be2e49eaf20e944a8ff74054bedea85d7aea3aff4f5382387e1664b3d0811` |
