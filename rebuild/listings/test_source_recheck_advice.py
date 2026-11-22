from unittest import TestCase

from rebuild.listings.source_recheck_advice import advise


class RecheckAdviceTests(TestCase):
    def test_accepts_only_an_exact_link_from_retained_evidence(self):
        root = 'https://directory.example.gov.br/concursos'
        html = b'<a href="/diario">Arquivo do jornal</a><a href="https://other.org/">Offsite</a>'
        observed = 'Arquivo do jornal | https://directory.example.gov.br/diario'
        self.assertEqual(advise(root,html,'diario',lambda *_: observed)['url'],
                         'https://directory.example.gov.br/diario')
        for selection in ('Outro | https://directory.example.gov.br/made-up',
                          'Offsite | https://other.org/'):
            self.assertEqual(advise(root,html,'diario',lambda *_: selection),{'status':'unresolved'})
