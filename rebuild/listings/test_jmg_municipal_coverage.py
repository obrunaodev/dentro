"""Verify scoped print sections, acquisition receipts and safe archive boundaries."""

from copy import deepcopy
from datetime import date
from unittest import TestCase

from rebuild.institutions.source import canonical, digest
from rebuild.listings import jmg_municipal_coverage as publisher


DAY = date(2026, 11, 24)
EXEC = 'municipal:executive:31:3101607'
LEG = 'municipal:legislative:31:3101607'
NEXT = 'municipal:legislative:31:3105400'
PLACES = {EXEC: ('Alfenas', 'MG'), LEG: ('Alfenas', 'MG'), NEXT: ('Barão de Cocais', 'MG')}
PAGES = ['''WWW.JORNALMINASGERAIS.MG.GOV.BR ANO 134 – Nº 216 – 1 PÁGINA BELO HORIZONTE, 24 DE Novembro DE 2026
DIÁRIO DOS MUNICÍPIOS MINEIROS
Alfenas
Prefeitura Municipal
Aviso de Processo Seletivo
Publicação da prefeitura.
2 cm -23 2283196 - 1
Câmara Municipal
Contrato da Câmara Municipal de Alfenas. Texto do instrumento.
2 cm -23 2283323 - 1
Barão de Cocais
Consórcio Público
Câmara Municipal
Comunicação da Câmara Municipal de Barão de Cocais.
2 cm -23 2283996 - 1''']


class JornalMunicipalCoverageTests(TestCase):
    def test_scopes_require_branch_and_complete_act_boundary(self):
        witnesses, leads = publisher.print_evidence(PAGES, DAY, PLACES)
        self.assertEqual({s: row['article_code'] for s, row in witnesses.items()},
                         {EXEC: '2283196', LEG: '2283323'})
        self.assertEqual([item['scope'] for item in leads], [EXEC])
        foreign = PAGES[0].replace('Câmara Municipal de Alfenas.', 'Câmara Municipal de Alfenas do Norte.')
        missing_boundary = PAGES[0].replace('2 cm -23 2283196 - 1', '')
        self.assertNotIn(LEG, publisher.print_evidence([missing_boundary], DAY, PLACES)[0])
        mislabeled = foreign.replace('Câmara Municipal de Alfenas do Norte.', 'Prefeitura Municipal de Alfenas.')
        for invalid in [foreign, mislabeled, PAGES[0].replace('Alfenas. Texto', 'Outro município. Texto')]:
            self.assertNotIn(LEG, publisher.print_evidence([invalid], DAY, PLACES)[0])

    def test_wrong_date_caderno_and_page_count_stay_unverified(self):
        for text in (PAGES[0].replace('24 DE', '23 DE'), PAGES[0].replace('1 PÁGINA', '2 PÁGINAS'),
                     PAGES[0].replace(publisher.TITLE.upper(), 'DIÁRIO DO EXECUTIVO')):
            with self.assertRaisesRegex(ValueError, 'cover differs'):
                publisher.print_evidence([text], DAY, PLACES)

    def test_current_municipal_scope_requires_exact_envelope_checkpoint(self):
        title = '/api/v1/Jornal/ObterEdicaoPorId/331358'
        url = publisher.ROOT.rstrip('/') + title
        listing = publisher.ROOT + 'api/v1/Jornal/ObterEdicaoPorDataPublicacao?dataPublicacao=2026-11-24'
        issuers, _ = publisher.print_evidence(PAGES, DAY, PLACES)
        doc = {'url': url, 'date': DAY.isoformat(), 'caderno': 331358,
               'pdf_sha256': 'a' * 64, 'source_sha256': 'b' * 64, 'pages': 1, 'issuers': issuers}
        root, profile = publisher.ROOT_ID, publisher.PROFILE
        payload = {'root': root, 'root_url': publisher.ROOT, 'adapter': profile['adapter'], 'day': DAY.isoformat(),
                   'state': 'checked', 'gaps': [], 'municipal_originals': [doc],
                   'requests': [{'url': link, 'parent': parent, 'status': 200, 'method': 'GET', 'sha256': checksum * 64}
                                for link, parent, checksum in [(publisher.ROOT, None, 'c'), (listing, publisher.ROOT, 'd'),
                                                                (url, listing, 'b')]]}
        _, proof = next(publisher.witnesses(DAY, payload, PLACES))
        proofs = [(EXEC, digest(canonical(proof)), proof), (LEG, digest(canonical(proof)), proof)]

        def attest(body):
            target = {'root': root, 'url': publisher.ROOT, 'profile': profile}
            inputs = digest(canonical([root, publisher.ROOT, profile, DAY.isoformat()]))
            return [row[0] for row in publisher.attest(target, DAY, inputs, digest(canonical(body)), body, proofs, PLACES)]

        self.assertEqual(attest(payload), [EXEC])
        for mutation in ('partial', 'envelope', 'publisher', 'page'):
            copy = deepcopy(payload)
            if mutation == 'partial':
                copy['state'] = 'partial'
            if mutation == 'envelope':
                copy['requests'][-1]['sha256'] = 'c' * 64
            if mutation == 'publisher':
                copy['requests'][0]['url'] = 'https://unrelated.gov.br/'
            if mutation == 'page':
                copy['municipal_originals'][0]['issuers'][EXEC]['page'] = 2
            with self.subTest(mutation=mutation):
                self.assertFalse(attest(copy))
