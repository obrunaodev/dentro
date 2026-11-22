from unittest import TestCase

from rebuild.listings.collective_choice_annex import choice_units


class CollectiveChoiceAnnexTests(TestCase):
    def test_annex_changes_reset_region_and_hide_candidate_fields(self):
        pages = [
            """ANEXO I
ESCOLHA DE LOTAÇÃO
ANALISTA COM FORMAÇÃO EM FISIOTERAPIA
. Sudeste I .Pessoa Exemplo .000000000001 .AC .1 .1ª .APS Cidade A
.Pessoa Exemplo .000000000002 .AC .2 .Não fez escolha .APS Cidade B
.Pessoa Exemplo .000000000003 .AC .3 .Não fez escolha .A definir
Este documento pode ser verificado no endereço eletrônico""",
            """.Pessoa Exemplo .000000000006 .AC .3 .1ª .APS Cidade D
. Região Não Qualificada .Pessoa Exemplo .000000000007 .AC .4 .1ª .APS Cidade E
.Pessoa Exemplo .000000000008 .AC .5 .1ª .APS Cidade F
ANEXO II
ESCOLHA DE LOTAÇÃO
LOTAÇÃO
ANALISTA COM FORMAÇÃO EM SERVIÇO SOCIAL
.Pessoa Exemplo .000000000004 .AC .1 .1ª .APS Cidade Indevida
. Sudeste II .Pessoa Exemplo .000000000005 .AC .1 .1ª .APS Cidade C""",
        ]
        self.assertEqual(choice_units(pages, ['Sudeste I', 'Sudeste II']), [
            ('analista', 'fisioterapia', 'sudeste i', 'cidade a'),
            ('analista', 'fisioterapia', 'sudeste i', 'cidade b'),
            ('analista', 'fisioterapia', 'sudeste i', 'cidade d'),
            ('analista', 'servico social', 'sudeste ii', 'cidade c'),
        ])

    def test_refuses_matching_page_codes_from_an_unofficial_response(self):
        from datetime import date
        from time import monotonic
        from rebuild.institutions.source import digest
        from rebuild.listings.collective_choice_annex import capture_choice_annex

        def mirrored(url, _allowed, _deadline, **_options):
            raw = b'%PDF-1.7\n05302026092900114'
            return {'requested_url':url, 'url':'https://example.org/reproduction.pdf',
                    'hops':[{'url':url,'status':302}], 'raw':raw,
                    'content_type':'application/pdf', 'sha256':digest(raw)}

        with self.assertRaisesRegex(ValueError, 'exact direct DOU PDF'):
            capture_choice_annex(date(2026,9,29),184,[114,115],'Edital nº 12',[],
                                 deadline=monotonic()+5,fetcher=mirrored)
        with self.assertRaisesRegex(ValueError, 'Consecutive official'):
            capture_choice_annex(date(2026,9,29),184,[114,116],'Edital nº 12',[],
                                 deadline=monotonic()+5,fetcher=mirrored)

    def test_city_lookup_leaves_homonyms_and_agency_aliases_unresolved(self):
        from rebuild.listings.collective_choice_annex import exact_agency_cities

        units = [('Analista','Fisioterapia','Sul',name)
                 for name in ('Cidade Nova','Cidade Nova Centro','Cidade Igual')]
        geography = [('1','Cidade Nova','SC'),('2','Cidade Igual','SC'),('3','Cidade Igual','RS')]
        self.assertEqual(exact_agency_cities('Agência Exemplo',units,geography),
            [('Agência Exemplo','Analista','Fisioterapia','Sul','Cidade Nova','SC')])

    def test_directory_requires_unambiguous_exact_agency_in_printed_region(self):
        from rebuild.listings.collective_choice_annex import exact_agency_cities

        geography = [('1', 'Cidade Igual', 'SC'), ('2', 'Cidade Igual', 'RS'),
                     ('3', 'Cidade Nova', 'SC')]
        directory = [('Sul', 'Cidade Igual – Centro', 'Cidade Igual', 'SC'),
                     ('Sul', 'Cidade Igual', 'Cidade Igual', 'SC'),
                     ('Sul', 'Cidade Igual', 'Cidade Igual', 'RS'),
                     ('Sudeste', 'Cidade Nova', 'Cidade Nova', 'SC'),
                     ('Sul', 'Cidade Nova', 'Cidade Inexistente', 'SC')]
        units = [('Analista', 'Fisioterapia', region, agency) for region, agency in [
            ('Sul', 'Cidade Igual-Centro'), ('Norte', 'Cidade Igual-Centro'),
            ('Sul', 'Cidade Igual'), ('Sul', 'Cidade Nova'), ('Sul', 'Cidade Igual Norte'),
            ('Sul', 'A definir')]]
        units.append(('Analista', 'Serviço Social', 'Sul', 'Cidade Igual - Centro'))
        self.assertEqual(exact_agency_cities('INSS', units, geography, directory=directory), [
            ('INSS', 'Analista', 'Fisioterapia', 'Sul', 'Cidade Igual', 'SC'),
            ('INSS', 'Analista', 'Serviço Social', 'Sul', 'Cidade Igual', 'SC'),
        ])
