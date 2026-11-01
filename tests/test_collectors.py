import hashlib
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs,urlsplit
from urllib.request import Request

from backend.collectors.protocols import parse_json,parse_html,request_for,render,validate_config
from backend.collectors.registry import collection_targets
from backend.collectors.sources import SafeRedirect,collect,search_window
from tests.collector_config import register_source,source_definition


class ConfiguredCollectionTest(unittest.TestCase):
    def test_concurso_navigation_does_not_require_the_full_search_phrase_or_it_role(self):
        source = register_source(config={'include_root': False})
        body = b'<a href="/concursos">Concursos</a><a href="/edital-contador-2024">Edital para Contador</a>'
        rows, _ = parse_html(body, source, source['url'])
        self.assertEqual(len(rows), 2)

    def test_wordpress_continuation_is_not_mistaken_for_a_completed_listing(self):
        source = register_source()
        _, metadata = parse_html(b'<a class="next page-numbers" href="/page/2/">Proxima pagina</a>', source, source['url'])
        self.assertEqual(metadata['next_url'], 'https://publisher.org.br/page/2/')

    def test_archive_navigation_is_retained_without_it_titles(self):
        source = register_source(config={'include_root': False})
        rows, _ = parse_html(b'<a href="/2024/">2024</a><a href="/archive/">Anteriores</a><a href="/contact/">Contato</a>', source, source['url'])
        self.assertEqual([row['title'] for row in rows], ['2024', 'Anteriores'])

    def test_historical_inventory_defers_every_role_without_downloading_documents(self):
        source = register_source(config={'include_root': False})
        body = b'<a href="/edital-contador-2024">Edital Contador</a><a href="/edital-2024">Edital TAE</a>'
        with patch('backend.collectors.sources.fetch', return_value=body), patch('backend.collectors.documents.fetch') as documents:
            result = collect(source['id'], inventory_only=True)
        documents.assert_not_called()
        self.assertEqual(len(result['observations']), 2)
        self.assertTrue(all(row['discovery_cursor']['pending'] == [row['url']] for row in result['observations']))
        self.assertTrue(result['search_batch']['listing_complete'])
        self.assertFalse(result['sweep_complete'])

    def test_municipal_research_never_selects_judiciary_or_autonomous_sources(self):
        definitions = [{**source_definition('https://publisher.org.br/' + branch), 'jurisdiction': 'municipal',
            'branch': branch, 'geography': {'jurisdiction': 'municipal', 'state': 'AA', 'municipality_id': '1100001'}}
            for branch in ('executive', 'legislative', 'judiciary', 'independent')]
        targets = collection_targets([{'scopes': ['municipal'], 'branches': ['executive', 'legislative', 'judiciary', 'independent'],
            'states': [{'code': 'AA', 'cities': [{'id': '1100001'}]}], 'sources': definitions}])
        self.assertEqual({item['branch'] for item in targets}, {'executive', 'legislative'})

    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.archive=Path(directory.name)
        env=patch.dict(os.environ,{'DENTRO_SOURCE_ARCHIVE':directory.name})
        env.start();self.addCleanup(env.stop)
        self.source=register_source(config={'include_root':False})

    def json_source(self,**changes):
        config={'items_path':'items','fields':{'title':'title','url':'url','published_at':'date','institution':'issuer'},
                'pagination':{'parameter':'page','start':1,'page_size_parameter':'limit','page_size':2,'total_path':'total'}}
        config.update(changes)
        return register_source(adapter='json',config=config)

    def payload(self,page,total=4):
        return json.dumps({'total':total,'items':[{'title':f'Edital {page}-{i}','url':f'/act/{page}-{i}','date':'2026-10-01','issuer':'Observed institution'} for i in range(2)]}).encode()

    def test_source_failure_is_explicit(self):
        with patch('backend.collectors.sources.fetch',side_effect=HTTPError(self.source['url'],503,'Unavailable',{},None)):
            result=collect(self.source['id'])
        self.assertEqual(result['status'],'failed')
        self.assertIn('HTTP 503',result['limitation'])
        self.assertFalse(result['sweep_complete'])

    def test_collection_archives_every_page_and_preserves_metadata(self):
        source=self.json_source()
        with patch('backend.collectors.sources.fetch',side_effect=[self.payload(1),self.payload(2)]):
            result=collect(source['id'],document_limit=0)
        self.assertEqual(len(result['observations']),4)
        self.assertEqual(result['search_batch']['pages_processed'],2)
        self.assertTrue(result['sweep_complete'])
        for record in result['search_batch']['pages']:
            self.assertEqual(hashlib.sha256((self.archive/record['archive_key']).read_bytes()).hexdigest(),record['sha256'])
        self.assertEqual(result['observations'][0]['institution'],'Observed institution')
        self.assertEqual(result['observations'][0]['source_definition']['branch'],'judiciary')
        self.assertEqual(result['observations'][0]['research_context'],source['research_context'])

    def test_bounded_pagination_freezes_range_and_resumes(self):
        source=self.json_source()
        with patch('backend.collectors.sources.fetch',return_value=self.payload(1)):
            first=collect(source['id'],document_limit=0,page_limit=1)
        cursor=first['search_batch']['next_cursor']
        self.assertEqual(cursor['page'],2)
        with patch('backend.collectors.sources.fetch',return_value=self.payload(2)) as fetch:
            second=collect(source['id'],document_limit=0,search_cursor=cursor)
        self.assertEqual(parse_qs(urlsplit(fetch.call_args.args[0]).query)['page'],['2'])
        self.assertTrue(second['sweep_complete'])
        self.assertEqual(second['search_batch']['start_date'],first['search_batch']['start_date'])

    def test_later_page_failure_retains_progress_and_retry_cursor(self):
        source=self.json_source()
        with patch('backend.collectors.sources.fetch',side_effect=[self.payload(1),HTTPError(source['url'],503,'Unavailable',{},None)]):
            result=collect(source['id'],document_limit=0)
        self.assertEqual(len(result['observations']),2)
        self.assertEqual(result['search_batch']['next_cursor']['page'],2)
        self.assertIn('HTTPError',result['search_batch']['failure'])
        self.assertFalse(result['sweep_complete'])

    def test_failed_archive_does_not_publish_unretained_observations(self):
        source=self.json_source()
        with patch('backend.collectors.sources.fetch',return_value=self.payload(1)),patch('backend.collectors.sources.archive_response',side_effect=OSError):
            result=collect(source['id'],document_limit=0)
        self.assertEqual(result['status'],'failed')
        self.assertEqual(result['observations'],[])

    def test_document_sweep_reuses_archived_listing(self):
        source=register_source(config={'include_root':False})
        listing=b''.join(f'<a href="/concurso-{i}">Concurso {i}</a>'.encode() for i in range(5))
        with patch('backend.collectors.sources.fetch',return_value=listing) as listing_fetch,patch('backend.collectors.documents.fetch',return_value=b'<main>Concurso publico</main>'):
            first=collect(source['id'],document_limit=3)
            second=collect(source['id'],document_limit=3,document_offset=first['document_batch']['next_offset'],search_cursor=first['search_batch']['next_cursor'])
        self.assertEqual(listing_fetch.call_count,1)
        self.assertEqual(second['document_batch']['processed'],2)
        self.assertTrue(second['search_batch']['cached_listing'])
        self.assertTrue(second['sweep_complete'])

    def test_force_refresh_ignores_cached_listing_and_old_positions(self):
        source=register_source(config={'include_root':False})
        listing=b'<a href="/concurso-1">Concurso 1</a><a href="/concurso-2">Concurso 2</a>'
        with patch('backend.collectors.sources.fetch',return_value=listing) as fetch,patch('backend.collectors.documents.fetch',return_value=b'<main>Concurso</main>'):
            first=collect(source['id'],document_limit=1)
            second=collect(source['id'],document_limit=1,document_offset=1,search_cursor=first['search_batch']['next_cursor'],force_refresh=True)
        self.assertEqual(fetch.call_count,2)
        self.assertEqual(second['document_batch']['offset'],0)

    def test_document_retry_backoff_does_not_hold_listing_cursor(self):
        source=register_source(config={'include_root':False})
        listing=b'<a href="/concurso-1">Concurso 1</a>'
        with patch('backend.collectors.sources.fetch',return_value=listing),patch('backend.collectors.documents.fetch') as fetch:
            result=collect(source['id'],document_retry_after={'https://publisher.org.br/concurso-1':'2999-01-01T00:00:00+00:00'})
        fetch.assert_not_called()
        self.assertEqual(result['document_batch']['deferred'],1)
        self.assertIsNone(result['search_batch']['next_cursor'])

    def test_html_follows_observed_continuation_without_matches(self):
        first=b'<a href="/page/2" rel="next">Next</a>'
        second=b'<a href="/concurso">Concurso</a>'
        with patch('backend.collectors.sources.fetch',side_effect=[first,second]):
            result=collect(self.source['id'],document_limit=0)
        self.assertEqual(result['search_batch']['pages_processed'],2)
        self.assertEqual(len(result['observations']),1)

    def test_html_continuation_is_resumable(self):
        with patch('backend.collectors.sources.fetch',return_value=b'<a rel="next" href="/page/2">Next</a>'):
            result=collect(self.source['id'],document_limit=0,page_limit=1)
        self.assertEqual(result['search_batch']['next_cursor']['next_url'],'https://publisher.org.br/page/2')

    def test_html_rejects_external_continuation(self):
        with patch('backend.collectors.sources.fetch',return_value=b'<a href="https://other.org.br/page/2" rel="next">Next</a>'):
            result=collect(self.source['id'],document_limit=0)
        self.assertEqual(result['status'],'failed')

    def test_root_label_does_not_become_document_issuer(self):
        source=register_source(label='Portal label')
        with patch('backend.collectors.sources.fetch',return_value=b'<a href="/concurso">Concurso</a>'):
            result=collect(source['id'],document_limit=0)
        self.assertTrue(all(item['institution'] is None for item in result['observations']))

    def test_public_requests_template_user_terms_and_frozen_dates(self):
        source=register_source(config={'request':{'query':{'q':'{search_terms}','from':'{from_date}','to':'{to_date}'}}})
        cursor={'page':1,'from_date':'2026-01-01','to_date':'2026-01-07'}
        url,data,headers=request_for(source,cursor)
        self.assertEqual(parse_qs(urlsplit(url).query),{'q':['concurso'],'from':['2026-01-01'],'to':['2026-01-07']})
        self.assertIsNone(data)

    def test_homepage_without_trailing_slash_preserves_origin_restrictions(self):
        source = register_source('https://publisher.org.br')
        self.assertEqual(request_for(source, {'page': 1})[0], 'https://publisher.org.br')
        for replacement in ({'path_prefix': '/publications/'}, {'allowed_hosts': ['other.org.br']}):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                request_for({**source, **replacement}, {'page': 1})

    def test_public_post_body_is_declarative_json(self):
        source=register_source(config={'request':{'method':'POST','body':{'term':'{search_terms}','page':'{page}'}}})
        _,data,headers=request_for(source,{'page':3})
        self.assertEqual(json.loads(data),{'term':'concurso','page':'3'})
        self.assertEqual(headers,{'Content-Type':'application/json'})

    def test_template_cannot_evaluate_attributes_or_missing_values(self):
        for value in ('{row.__class__}','{row[secret]}','{missing}','{row!r}','{row:>1000000}'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                render(value,{'row':'literal'})

    def test_unknown_sources_are_rejected(self):
        with self.assertRaises(ValueError):
            collect('not-configured')

    def test_invalid_batches_fail_before_network(self):
        with patch('backend.collectors.sources.fetch') as fetch:
            for options in ({'document_limit':11},{'document_offset':-1},{'page_limit':0},{'document_limit':True},{'force_refresh':'yes'}):
                with self.subTest(options=options),self.assertRaises(ValueError):
                    collect(self.source['id'],**options)
        fetch.assert_not_called()

    def test_cursor_rejects_other_source_or_reversed_dates(self):
        for cursor in ({'source':'other','start_date':'2026-01-01','end_date':'2026-01-02','page':1},
                       {'source':self.source['id'],'start_date':'2026-02-01','end_date':'2026-01-02','page':1}):
            with self.assertRaises(ValueError):
                search_window(self.source,cursor,7)

    def test_redirect_cannot_forward_credentials_to_another_host(self):
        request=Request('https://publisher.org.br/a',headers={'Authorization':'Bearer private'})
        with self.assertRaises(ValueError):
            SafeRedirect().redirect_request(request,None,302,'Found',{},'https://other.org.br/b')

    def test_structured_listings_reject_untrusted_article_urls(self):
        source=self.json_source()
        body=json.dumps({'total':1,'items':[{'title':'Edital','url':'https://169.254.169.254/metadata'}]}).encode()
        with self.assertRaises(ValueError):
            parse_json(body,source,source['url'])

    def test_embedded_json_mapping_has_no_publisher_specific_selector(self):
        source=self.json_source(embedded_json_id='user-selected-payload')
        body=b'<script id="user-selected-payload">'+self.payload(1)+b'</script>'
        rows,_=parse_json(body,source,source['url'])
        self.assertEqual(len(rows),2)
        with self.assertRaises(ValueError):
            parse_json(b'<script id="different">{}</script>',source,source['url'])

    def test_url_templates_use_only_literal_row_fields(self):
        source=self.json_source(url_template='/editions/{identifier}')
        rows,_=parse_json(json.dumps({'total':1,'items':[{'title':'Edital','identifier':'2026-01'}]}).encode(),source,source['url'])
        self.assertEqual(rows[0]['url'],'https://publisher.org.br/editions/2026-01')

    def test_bad_configuration_fails_at_validation(self):
        for config in ({'execute':'code'}, {'request':{'method':'DELETE'}}, {'fields':{'title':5}}, {'pagination':{'page_size':0}}, {'include_terms':'concurso'}, {'act_boundary':{'end_pattern':'['}}, {'act_boundary':{'end_pattern':'(a+)+$'}}, {'document':{'text_path':5}}, {'filters':{'kind':'invalid'}}, {'request':{'url':[]}}, {'pagination':{'page_size_parameter':'limit'}}, {'backfill':'yes'}):
            with self.subTest(config=config),self.assertRaises(ValueError):
                source_definition(config=config)

    def test_homologation_and_results_links_are_not_silently_dropped(self):
        source=source_definition(config={'include_root':False,'include_terms':['homologação','resultado']})
        rows,_=parse_html('<a href="/homologacao">Homologação do concurso</a><a href="/resultado">Resultado final</a>'.encode(),source,source['url'])
        self.assertEqual(len(rows),2)

    def test_dynamic_query_parameters_replace_static_values_in_the_supplied_root(self):
        source=register_source('https://publisher.org.br/search?q=old&other=keep',config={'request':{'query':{'q':'{search_terms}'}}})
        url,_,_=request_for(source,{'page':1})
        self.assertEqual(parse_qs(urlsplit(url).query),{'q':['concurso'],'other':['keep']})
