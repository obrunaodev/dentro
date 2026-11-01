import unittest

from app.catalog_metadata import institution_aliases, public_lifecycle


class PublicCatalogMetadataTest(unittest.TestCase):
    def test_comparative_contest_homologation_cannot_finalize_focal_contest_with_same_number(self):
        opening = {'url': 'https://trt3.jus.br/opening.pdf', 'status': 'extracted',
                   'pages': [{'page': 1, 'text': 'EDITAL 01/2026 DE ABERTURA. Concurso público.'}]}
        other = {'url': 'https://trt2.jus.br/final.pdf', 'status': 'extracted',
                 'pages': [{'page': 1, 'text': 'HOMOLOGO o resultado final do concurso público regido pelo Edital 01/2026.'}]}
        observations = [{'url': 'https://trt3.jus.br/concurso', 'title': 'TRT3', 'documents': [opening]},
                        {'url': 'https://trt2.jus.br/concurso', 'title': 'TRT2', 'relationship': 'similar', 'documents': [other]}]
        item = {'status': 'published', 'source_url': opening['url']}
        result = public_lifecycle(item, observations)
        self.assertEqual(result['stage'], 'published')
        self.assertEqual(result['evidence']['finalization'], [])
        other['relationship'] = 'similar'
        observations[1].pop('relationship')
        self.assertEqual(public_lifecycle(item, observations)['stage'], 'published')

    def test_only_literally_supplied_acronyms_become_aliases(self):
        self.assertEqual(institution_aliases('Empresa Pública Regional (EPR)'), ['EPR'])
        self.assertEqual(institution_aliases('Agência de Dados — AD'), ['AD'])
        self.assertEqual(institution_aliases('Agência de Dados'), [])
        self.assertEqual(institution_aliases('Banco Central do Brasil'), [])

    def test_generic_bank_listing_with_incidental_notice_reference_cannot_change_dates(self):
        opening = {'url': 'https://official.example/opening.pdf', 'media_type': 'application/pdf',
                   'pages': [{'page': 1, 'text': 'EDITAL 01/2026 DE ABERTURA. Inscrições: 01/10/2026 a 30/10/2026.'}]}
        listing = {'url': 'https://bank.example/', 'media_type': 'text/html',
                   'pages': [{'page': 1, 'text': 'Concursos. Edital 01/2026. Inscrições: 01/11/2026 a 30/11/2026.'}]}
        observation = {'url': 'https://official.example/concurso', 'title': 'Concurso', 'documents': [opening, listing]}
        result = public_lifecycle({'status': 'published', 'source_url': opening['url']}, [observation])
        self.assertEqual(result['registration_closes_at'], '2026-10-30T23:59:59-03:00')
        self.assertEqual(result['conflicts'], [])


if __name__ == '__main__':
    unittest.main()


class MetadataAdmissionLifecycleTest(unittest.TestCase):
    def test_current_official_metadata_closes_only_the_matching_edition(self):
        from collectors.admission import admitted_observation
        observation = admitted_observation('unconfigured', {'url': 'https://official.example.org/contest',
            'title': 'Concurso 1/2026', 'contest_metadata': {'notice_id': '1/2026', 'status_text': 'Inscrições encerradas'}})
        item = {'status': 'published', 'source_url': 'https://official.example.org/opening.pdf',
                'details': {'notice_id': '1/2026'}}
        self.assertEqual(public_lifecycle(item, [observation])['stage'], 'registration_closed')
        item['details']['notice_id'] = '2/2026'
        self.assertEqual(public_lifecycle(item, [observation])['stage'], 'published')

    def test_comparative_metadata_cannot_close_focal_contest(self):
        from collectors.admission import admitted_observation
        observation = admitted_observation('unconfigured', {'url': 'https://other.example.org/contest',
            'relationship': 'similar', 'title': 'Concurso 1/2026',
            'contest_metadata': {'notice_id': '1/2026', 'status_text': 'Inscrições encerradas'}})
        item = {'status': 'published', 'source_url': 'https://official.example.org/opening.pdf',
                'details': {'notice_id': '1/2026'}}
        self.assertEqual(public_lifecycle(item, [observation])['stage'], 'published')
