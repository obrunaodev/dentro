"""Check shared-publisher geography and native entity identity."""
from unittest import TestCase

import json

from tools.build_national_coverage import ciga_entities, municipal_portal_rows, pntp_rows


class PublisherDirectoryTests(TestCase):
    def test_direct_capture_preserves_power_and_requires_official_rename_evidence(self):
        locality = [('3100001', 'MG', 'Nome Novo')]
        capture = ['3100001', 'https://nometradicional.mg.gov.br/', 'Câmara Municipal de Nome Antigo', 'a' * 64]
        alias = {'alias': 'Nome Antigo', 'url': 'https://www.mg.gov.br/lei',
                 'excerpt': 'Nome Antigo passa a se chamar Nome Novo', 'sha256': 'b' * 64}
        raw = lambda item: json.dumps([item]).encode()
        with self.assertRaisesRegex(ValueError, 'Unexpected evidence'):
            list(municipal_portal_rows(raw(capture), locality))
        code, branch, lead = next(municipal_portal_rows(raw(capture + [alias]), locality))
        self.assertEqual((code, branch, lead['name_evidence']), ('3100001', 'legislative', alias))
        with self.assertRaisesRegex(ValueError, 'lacks official'):
            list(municipal_portal_rows(raw(capture + [dict(alias, url='https://example.com/lei')]), locality))

    def test_preserves_entities_under_their_reported_municipality(self):
        raw = b'''<h2><a href="/town">Example Town</a></h2>
        <ul class="entidades-publicadoras">
        <li><a href="/?codigoEntidade=4">Prefeitura</a></li>
        <li><a href="/?codigoEntidade=6">Camara</a></li></ul>'''
        groups = ciga_entities(raw, [('4200001', 'SC', 'Example-Town')])
        self.assertEqual([row['provider_id'] for row in groups['4200001']], ['4', '6'])

    def test_rejects_off_origin_referral_and_unknown_municipality(self):
        raw = b'''<h2><a href="/town">Example Town</a></h2>
        <ul class="entidades-publicadoras">
        <li><a href="https://other.example.org/?codigoEntidade=4">Prefeitura</a></li></ul>'''
        with self.assertRaisesRegex(ValueError, 'does not match IBGE'):
            ciga_entities(raw, [])
        with self.assertRaisesRegex(ValueError, 'Unexpected CIGA publisher identity'):
            ciga_entities(raw, [('4200001', 'SC', 'Example Town')])

    def test_shared_publishers_map_only_exact_authority_in_their_uf(self):
        from tools.build_national_coverage import sigpub_entities

        raw = json.dumps({'url': 'https://www.diariomunicipal.com.br/', 'publishers': [{
            'uf': 'MG', 'url': 'https://www.diariomunicipal.com.br/example/',
            'search': 'https://www.diariomunicipal.com.br/example/pesquisar', 'sha256': 'a' * 64,
            'entities': [['23', 'Prefeitura de Exemplo'], ['24', 'Câmara Municipal de Exemplo'],
                         ['25', 'Consórcio Municipal de Exemplo'], ['26', 'Prefeitura de Outra Cidade']],
        }]}).encode()
        cities = [('3100001', 'MG', 'Exemplo'), ('5100001', 'MT', 'Exemplo')]
        self.assertEqual([(city, route['branch'], route['entity_id']) for city, route in sigpub_entities(raw, cities)],
                         [('3100001', 'executive', '23'), ('3100001', 'legislative', '24')])

    def test_transparency_directory_preserves_exact_identity_and_jurisdiction(self):
        def entry(power, level, code, city):
            return ['1', power, level, 'Órgão Exemplo', 'Minas Gerais', '53', code, city,
                    'https://exemplo.mg.gov.br/']

        raw = json.dumps({
            'url': 'https://cdn.atricon.org.br/public.zip', 'workbook_sha256': 'a' * 64,
            'rows': [entry('Executivo', 'Municipal', '3100001', 'Exemplo'),
                     entry('Executivo', 'Municipal', '3100001', 'Outro'),
                     entry('Judiciário', 'Municipal', '3100001', 'Exemplo'),
                     entry('Judiciário', 'Estadual', '3100001', 'Exemplo')],
        }).encode()
        leads = list(pntp_rows(raw, [('3100001', 'MG', 'Exemplo')]))
        self.assertEqual([(code, level, branch) for code, level, branch, _ in leads],
                         [('3100001', 'Municipal', 'executive'), ('3100001', 'Estadual', 'judiciary')])
        self.assertEqual(leads[0][3]['entity_id'], '53')
