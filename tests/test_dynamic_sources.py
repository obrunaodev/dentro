import copy
import unittest
from unittest.mock import patch

from backend.collectors.registry import collection_targets, collect_target, register_targets, target, validate_source
from backend.collectors.sources import collect_all
from tests.collector_config import source_definition


class DynamicSourceTest(unittest.TestCase):
    def test_official_construction_files_are_not_concurso_followups(self):
        from backend.collectors.documents import eligible_followup
        parent = 'https://publisher.example.org/concursos'
        self.assertFalse(eligible_followup('fixture', parent,
            'https://publisher.example.org/transparencia/prestacao-de-contas/obras/download/cronograma.pdf',
            'Cronograma', {}))
        self.assertTrue(eligible_followup('fixture', parent,
            'https://publisher.example.org/concurso/2026/cronograma.pdf', 'Cronograma do concurso', {}))
    def preferences(self, **changes):
        value = {'scopes':['federal','state','municipal'], 'branches':['executive','legislative','judiciary','independent'],
                 'states':[{'code':'XY','name':'User state','cities':[{'id':'1234567','name':'User city'}]}],
                 'search_terms':['concurso'], 'role_terms':['Analista de dados'], 'sources':[]}
        value.update(changes)
        return value

    def test_unconfigured_collection_performs_no_network_requests(self):
        with patch('backend.collectors.sources.fetch') as network:
            self.assertEqual(collect_all(), [])
            self.assertEqual(collect_all([self.preferences()]), [])
        network.assert_not_called()

    def test_sources_are_entirely_supplied_by_user(self):
        source = source_definition('https://unseen-publisher.org.br/editions')
        sources = collection_targets([self.preferences(sources=[source])])
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]['url'], source['url'])
        self.assertEqual(sources[0]['research_context']['role_terms'], ['Analista de dados'])

    def test_three_powers_are_distinct_from_government_levels(self):
        sources = [source_definition('https://publisher.org.br/' + branch, branch=branch) for branch in ('executive','legislative','judiciary')]
        items = collection_targets([self.preferences(sources=sources)])
        self.assertEqual({item['branch'] for item in items}, {'executive','legislative','judiciary'})

    def test_unselected_branch_is_not_collected(self):
        source = source_definition(branch='judiciary')
        self.assertEqual(collection_targets([self.preferences(branches=['legislative'],sources=[source])]), [])

    def test_unselected_state_and_city_are_not_collected(self):
        geography = {'jurisdiction':'municipal','state':'XY','municipality_id':'7654321'}
        source = source_definition(jurisdiction='municipal', branch='legislative', geography=geography)
        self.assertEqual(collection_targets([self.preferences(sources=[source])]), [])

    def test_selected_state_and_city_are_collected(self):
        source = source_definition(jurisdiction='municipal',branch='legislative',geography={'jurisdiction':'municipal','state':'XY','municipality_id':'1234567'})
        self.assertEqual(len(collection_targets([self.preferences(sources=[source])])), 1)

    def test_disabled_source_is_not_scheduled(self):
        self.assertEqual(collection_targets([self.preferences(sources=[source_definition(enabled=False)])]), [])

    def test_source_identity_ignores_submitted_ids(self):
        source = source_definition()
        self.assertEqual(validate_source({**source,'id':'attacker-supplied'})['id'], source['id'])
        self.assertNotEqual(validate_source({**source,'url':source['url']+'?different=1'})['id'], source['id'])

    def test_same_source_different_user_queries_have_separate_cursors(self):
        source = source_definition()
        items = collection_targets([self.preferences(sources=[source],search_terms=['concurso']),self.preferences(sources=[source],search_terms=['autorização'])])
        self.assertEqual(len(items), 2)
        self.assertNotEqual(items[0]['id'],items[1]['id'])
        for item in items:
            self.assertEqual(target(item['id']),item)

    def test_same_source_different_states_have_separate_cursors(self):
        source = source_definition()
        first = self.preferences(sources=[source])
        second = self.preferences(sources=[source],states=[{'code':'AB','name':'Other','cities':[]}])
        self.assertEqual(len(collection_targets([first,second])),2)

    def test_equivalent_preferences_deduplicate_with_order_independent_identity(self):
        source = source_definition()
        first = self.preferences(sources=[source],search_terms=['edital','concurso'])
        second = self.preferences(sources=[source],search_terms=['concurso','edital'])
        self.assertEqual(len(collection_targets([first,second])),1)

    def test_registered_values_are_independent_copies(self):
        source = source_definition()
        register_targets([source])
        target(source['id'])['config']['different'] = True
        self.assertEqual(target(source['id'])['config'],{})

    def test_invalid_or_private_roots_are_rejected(self):
        for url in ('http://publisher.org.br/','https://127.0.0.1/','https://169.254.169.254/', 'https://name:secret@publisher.org.br/', 'https://localhost/', 'https://publisher.org.br:8443/'):
            with self.subTest(url=url),self.assertRaises(ValueError):
                source_definition(url)

    def test_unknown_adapter_branch_or_geography_is_rejected(self):
        for changes in ({'adapter':'publisher-specific'},{'branch':'unknown'},{'jurisdiction':'XY'},{'geography':{'jurisdiction':'state'}},{'enabled':'yes'}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                source_definition(**changes)

    def test_source_definition_requires_consistent_public_hosts(self):
        for hosts in ([],['127.0.0.1'],['https://publisher.org.br'],['other.org.br']):
            with self.subTest(hosts=hosts),self.assertRaises(ValueError):
                source_definition(allowed_hosts=hosts)

    def test_collect_target_preserves_context_bound_identity(self):
        item = collection_targets([self.preferences(sources=[source_definition(config={'include_root':False})])])[0]
        with patch('backend.collectors.sources.fetch',return_value=b'<main>No matching publications</main>'):
            result = collect_target(item,document_limit=0)
        self.assertEqual(result['source'],item['id'])
        self.assertTrue(result['sweep_complete'])

    def test_history_never_trusts_another_accounts_registered_source(self):
        from backend.collectors.documents import permitted_url
        from backend.collectors.history import history_candidates
        from datetime import date
        own=source_definition('https://owner.org.br/concursos')
        other=source_definition('https://different-account.org.br/concursos')
        register_targets([own,other])
        focus={'id':'focused','title':'Concurso 2026','institution':'Institution',
               'source_url':other['url'],'source_definition':own}
        self.assertFalse(permitted_url('history',other['url']))
        self.assertEqual(history_candidates(focus,date(2026,10,31)),[])
        self.assertEqual(history_candidates({**focus,'source_url':own['url'],'source_definition':None},date(2026,10,31)),[])

    def test_history_accepts_only_the_candidates_explicit_observed_chain(self):
        from backend.collectors.history import history_candidates
        from datetime import date
        own=source_definition('https://owner.org.br/act/1')
        focus={'id':'focused','title':'Concurso 2026','institution':'Institution',
               'source_url':'https://new-organizer.org.br/concursos/1','source_definition':own,
               'details':{'diary_origin':{'act_url':own['url']}, 'source_authorities': [
                   {'url': 'https://new-organizer.org.br/concursos/1', 'role': 'organizer',
                    'discovered_from': own['url'], 'evidence': 'Banca organizadora (test fixture)'}]}}
        self.assertEqual(len(history_candidates(focus,date(2026,10,31))),1)
        focus['details']['diary_origin']['act_url']='https://different-account.org.br/act'
        self.assertEqual(history_candidates(focus,date(2026,10,31)),[])

    def test_history_result_echoes_research_key_and_is_marked_historical(self):
        from backend.collectors.history import collect_history
        from datetime import date
        import tempfile,os
        own=source_definition('https://owner.org.br/act/1')
        focus={'id':'focused','title':'Concurso 2026','institution':'Institution',
               'source_url':own['url'],'source_definition':own,'history_research_key':'owned-scope-key'}
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{'DENTRO_SOURCE_ARCHIVE':directory}),patch('backend.collectors.documents.fetch',return_value=b'<article>Official archive</article>'):
            result=collect_history(focus,date(2026,10,31))
        self.assertEqual(result['history_research_key'],'owned-scope-key')
        self.assertEqual(result['observations'][0]['source_definition']['role'],'history')

    def test_nullable_geography_keys_are_normalized_before_identity_hashing(self):
        absent=source_definition(geography={'jurisdiction':'federal'})
        explicit=source_definition(geography={'jurisdiction':'federal','state':None,'municipality_id':None})
        self.assertEqual(absent['geography'],{'jurisdiction':'federal','state':None,'municipality_id':None})
        self.assertEqual(absent['id'],explicit['id'])

    def test_optional_state_name_requires_bounded_nonempty_text(self):
        for name in (None,5,'','  ','x'*161):
            with self.subTest(name=name),self.assertRaises(ValueError):
                source_definition(geography={'jurisdiction':'federal','state_name':name})
        result=source_definition(geography={'jurisdiction':'federal','state_name':'User supplied state'})
        self.assertEqual(result['geography']['state_name'],'User supplied state')
