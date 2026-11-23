"""Check shared-publisher geography and native entity identity."""
from unittest import TestCase

from tools.build_national_coverage import ciga_entities


class PublisherDirectoryTests(TestCase):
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
