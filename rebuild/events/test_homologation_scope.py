"""Keep scoped results from finalizing the parent concurso."""
from unittest import TestCase

from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.events.homologation_scope import homologation_scope


class HomologationScopeTests(TestCase):
    def test_partial_act_is_retained_without_closing_the_parent(self):
        clause = ('Torna público e homologa o resultado definitivo da classificação final das pessoas candidatas '
                  'habilitadas às vagas imediatas e à lista de espera dos cargos submetidos à Fase 5.')
        act = {'identity': {'issuer_id': 'institution:' + 'a' * 64, 'kind': 'edital',
                            'identifier': '47', 'signed_on': '2026-01-02'},
               'references': [],
               'beneficiary': {'institution_id': 'institution:' + 'a' * 64, 'name': 'Órgão Federal',
                               'level': 'federal', 'power': 'executive', 'jurisdiction_uf': None,
                               'jurisdiction_city': None},
               'published_on': '2026-01-02', 'lifecycle': None,
               'source': {'url': 'https://example.gov.br/act', 'document_digest': 'b' * 64, 'proof_id': 'c' * 64},
               'facts': {'official_clause': clause}}
        self.assertEqual(homologation_scope(clause), 'partial')
        validate_evidence(act)
        with self.assertRaisesRegex(ValueError, 'cannot close'):
            validate_evidence(act | {'lifecycle': 'finalized'})

    def test_requires_operative_language_and_explicit_scope(self):
        self.assertIsNone(homologation_scope('O provimento depende da homologação do resultado final.'))
        self.assertEqual(homologation_scope('Homologa o resultado final.'), 'unresolved')
        self.assertEqual(homologation_scope('Homologa o resultado final do concurso público em sua totalidade.'),
                         'whole')
