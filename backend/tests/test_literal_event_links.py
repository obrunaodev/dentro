"""Validate configured literal downloads at the untrusted HTML/configuration boundary."""
import copy
import html
import unittest

from collectors.literal_event_links import literal_pdf_link,validate_literal_link
from collectors.registry import validate_source
from collectors.protocols import parse_html

DATE=r'/(?P<year>[0-9]{4})-(?P<month>[0-9]{2})-(?P<day>[0-9]{2})-'


class LiteralEventLinksTest(unittest.TestCase):
    def setUp(self):
        self.rule={'attribute':'onclick','function':'OpenPublication','date_pattern':DATE}
        self.source={'adapter':'html','label':'Public publisher','url':'https://publisher.example.org/publications/',
            'allowed_hosts':['publisher.example.org'],'path_prefix':'/publications/','jurisdiction':'federal',
            'branch':'executive','role':'gazette','geography':{'jurisdiction':'federal'},
            'config':{'listing_tag':'main','record_reader':{'record':{'tag':'article'},'link':{'tag':'a'},
                'fields':{'title':{'tag':'a'}},'kind':'publication','literal_link':self.rule}}}

    def parse(self,event,extra='',source=None,href='#'):
        body=('<main><article><a href="'+html.escape(href,quote=True)+'" onclick="'+html.escape(event,quote=True)+
              '">Published edition</a>'+extra+'</article></main>').encode()
        selected=validate_source(self.source if source is None else source)
        return parse_html(body,selected,selected['url'])

    def test_single_and_double_quotes_whitespace_and_query_are_literal(self):
        for event in ("OpenPublication('/publications/2024-02-29-edition.pdf');",
                      ' OpenPublication ( "/publications/2024-02-29-edition.pdf?format=original" ) ; '):
            with self.subTest(event=event):
                records,meta=self.parse(event)
                record=records[0]
                self.assertEqual(record['published_at'],'2024-02-29')
                self.assertEqual(record['record_type'],'publication')
                self.assertEqual(record['field_evidence']['url']['function'],'OpenPublication')
                self.assertEqual([link['url'] for link in record['observed_links']],[record['url']])
                self.assertEqual(meta['exhaustion'],'unknown')

    def test_callback_attribute_and_publisher_are_configurable(self):
        source=copy.deepcopy(self.source)
        source['url']='https://another.example.org/editions/'
        source['allowed_hosts']=['another.example.org']
        source['path_prefix']='/editions/'
        rule=source['config']['record_reader']['literal_link']
        rule.update(attribute='data-download',function='ShowEdition')
        body=b'<main><article><a href="#" data-download="ShowEdition(\'/editions/2026-12-01-file.pdf\')">Official edition</a></article></main>'
        records,_=parse_html(body,validate_source(source),source['url'])
        self.assertEqual(records[0]['url'],'https://another.example.org/editions/2026-12-01-file.pdf')
        self.assertEqual(records[0]['published_at'],'2026-12-01')

    def test_dynamic_ambiguous_or_additional_script_is_rejected(self):
        events=["OpenPublication(prefix+'/publications/2025-09-09-file.pdf')",'OpenPublication(url)',
            "OpenPublication('/publications/2025-09-09-file.pdf'); other()",'OpenPublication(other())',
            "OpenPublication('/publications/2025-09-09-file.pdf',false)",
            'OpenPublication(`/publications/2025-09-09-file.pdf`)',
            "OpenPublication('/publications/2025-09-09-file.pdf'/*comment*/)",
            "DifferentCallback('/publications/2025-09-09-file.pdf')",'',
            r"OpenPublication('/publications/2025-09-09-\u0061.pdf')"]
        for event in events:
            with self.subTest(event=event),self.assertRaises(ValueError):
                self.parse(event)

    def test_external_navigation_private_or_wrong_namespace_never_yields_records(self):
        urls=['https://external.example.org/publications/2025-09-09-file.pdf',
            '//external.example.org/publications/2025-09-09-file.pdf',
            'https://user:password@publisher.example.org/publications/2025-09-09-file.pdf',
            'https://127.0.0.1/publications/2025-09-09-file.pdf','javascript:alert(1)',
            '#','?page=1','/publications/2025-09-09-file.pdf#page=2',
            '/outside/2025-09-09-file.pdf','/publications/%2e%2e/outside/2025-09-09-file.pdf',
            '/publications/2025-09-09-file.html','/publications/2025-09-09- file.pdf',
            '/publications/2025-09-09-file.pdf?x=%0aheader']
        for url in urls:
            with self.subTest(url=url),self.assertRaises(ValueError):
                self.parse("OpenPublication('"+url+"')")

    def test_date_is_required_unique_and_a_real_calendar_date_when_configured(self):
        for path in ('/publications/no-date.pdf','/publications/2025-02-29-file.pdf',
                     '/publications/2025-13-01-file.pdf','/publications/2025-09-00-file.pdf',
                     '/publications/2025-09-01-a/2025-09-02-b.pdf'):
            with self.subTest(path=path),self.assertRaises(ValueError):
                self.parse("OpenPublication('"+path+"')")

    def test_visible_date_disagreement_is_not_silently_overridden(self):
        self.source['config']['record_reader']['fields']['published_at']={'tag':'time','attribute':'datetime'}
        event="OpenPublication('/publications/2025-09-09-file.pdf')"
        for displayed in ('2025-09-08','invalid'):
            with self.subTest(displayed=displayed),self.assertRaisesRegex(ValueError,'conflicts'):
                self.parse(event,'<time datetime="'+displayed+'">date</time>')
        records,_=self.parse(event,'<time datetime="2025-09-09">date</time>')
        self.assertEqual(records[0]['published_at'],'2025-09-09')

    def test_missing_or_multiple_callback_elements_are_not_arbitrarily_selected(self):
        with self.assertRaises(ValueError):
            self.parse("OpenPublication('/publications/2025-09-09-file.pdf')",'<a href="#">another</a>')
        body=b'<main><article><a href="/publications/file.pdf">PDF without configured callback</a></article></main>'
        with self.assertRaises(ValueError):
            parse_html(body,validate_source(self.source),self.source['url'])

    def test_invalid_configuration_is_rejected_before_reading_html(self):
        rules=[None,{},[],{'attribute':'href','function':'Open'},
            {'attribute':'onclick','function':'window.open'},
            {'attribute':'onclick','function':'Open(); other'},
            {'attribute':'onclick','function':'Open','extra':True},
            {'attribute':'onclick','function':'Open','date_pattern':'(?P<year>[0-9]{4})'},
            {'attribute':'onclick','function':'Open','date_pattern':'('},
            {'attribute':'onclick','function':'Open','date_pattern':'x'*301}]
        for rule in rules:
            with self.subTest(rule=rule),self.assertRaises(ValueError):
                validate_literal_link(rule)
        for kind in ('navigation','listing','contest_candidate','unresolved'):
            self.source['config']['record_reader']['kind']=kind
            with self.subTest(kind=kind),self.assertRaises(ValueError):
                validate_source(self.source)

    def test_ordinary_href_readers_retain_existing_behavior(self):
        source=copy.deepcopy(self.source)
        del source['config']['record_reader']['literal_link']
        records,_=self.parse('unrelated()',source=source,href='/publications/original.pdf')
        self.assertEqual(records[0]['url'],'https://publisher.example.org/publications/original.pdf')
        self.assertIsNone(records[0]['published_at'])

    def test_unrelated_href_is_not_forwarded_as_an_attachment(self):
        records,_=self.parse("OpenPublication('/publications/2025-09-09-file.pdf')",href='https://www.youtube.com/watch?v=unrelated')
        self.assertEqual(records[0]['observed_links'],[{'url':records[0]['url'],'label':'Published edition'}])

    def test_publication_can_use_a_visible_date_instead_of_a_filename_date(self):
        del self.rule['date_pattern']
        with self.assertRaisesRegex(ValueError,'observed date mapping'):
            validate_source(self.source)
        self.source['config']['record_reader']['fields']['published_at']={'tag':'time','attribute':'datetime'}
        event="OpenPublication('/publications/file.pdf')"
        records,_=self.parse(event,'<time datetime="2026-01-02">date</time>')
        self.assertEqual(records[0]['published_at'],'2026-01-02')
        for extra in ('','<time datetime="invalid">date</time>'):
            with self.subTest(extra=extra),self.assertRaises(ValueError):
                self.parse(event,extra)

    def test_undated_attachment_is_explicit_and_not_a_publication(self):
        del self.rule['date_pattern']
        self.source['config']['record_reader']['kind']='attachment'
        records,_=self.parse("OpenPublication('/publications/material.pdf')")
        self.assertEqual(records[0]['record_type'],'attachment')
        self.assertIsNone(records[0]['published_at'])

    def test_literal_events_are_bounded(self):
        with self.assertRaises(ValueError):
            literal_pdf_link('OpenPublication("'+'a'*4096+'")',self.rule,self.source['url'])
