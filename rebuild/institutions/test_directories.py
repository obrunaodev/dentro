"""Row accounting, source evidence integrity, and institutional gap semantics."""
import base64
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

from rebuild.institutions.directories import bounded_capture
from rebuild.institutions.directory_capture import policies, read_packet, unpack
from rebuild.institutions.directory_html import ListingError, enumerate_listing
from rebuild.institutions.directory_report import family_report
from rebuild.core.encoding import canonical, digest


def fixture_policy(key='synthetic-one'):
    return {'key':key,'provider':'synthetic-operator','url':'https://directory.example.gov.br/list',
            'territory':None,'territory_kind':'federal','layout':'grouped_rows','root':{'id':'scope'},
            'title':'Directory','scope':'Rollback-only test.','groups':{'Mixed':[]},
            'name_rules':[['Mixed','^House','legislative_house'],['Mixed','^Court','court']],
            'compare':['legislative_house','court'],'unassessed':{},'inapplicable':{},'comparison_seeds':[]}


def fixture_html(entries):
    rows = ''.join(f'<div class="views-row"><div class="title-estrutura-governamental"><a href="{href}">{name}</a></div></div>'
                   for href,name in entries)
    return ('<html><head><title>Directory</title></head><body><a href="/menu">Menu</a><div id="scope">'
            '<div class="view-content"><div class="views-row"><h3 class="js-views-accordion-group-header">Mixed</h3>'
            + rows + '</div></div></div></body></html>')


def fixture_packet(policy, text, start):
    end = start + timedelta(milliseconds=1)
    pkt = {'schema_version':1,'scope_key':policy['key'],'policy_digest':digest(canonical(policy)),
           'url':policy['url'],'started_at':start.isoformat(),'retrieved_at':end.isoformat(),
           'outcome':'unavailable' if text is None else 'fetched'}
    if text is not None:
        raw = text.encode()
        pkt['document'] = {'url':policy['url'],'source_key':policy['key'],'retrieved_at':end.isoformat(),
            'content_type':'text/html','etag':None,'last_modified':None,'sha256':digest(raw),'raw_base64':base64.b64encode(raw).decode()}
    return pkt


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.p = fixture_policy()
        self.html = fixture_html([('/first','House A'),('/second','Court B')])

    def test_variable_membership_and_rename_keep_native_identity(self):
        old = {r['native_id']:r for r in enumerate_listing(self.html,self.p)}
        newer = {r['native_id']:r for r in enumerate_listing(fixture_html([('/second','Court C'),('/third','Court D')]),self.p)}
        self.assertEqual(len(old),2)
        self.assertEqual(len(old.keys() & newer.keys()),1)
        key = (old.keys() & newer.keys()).pop()
        self.assertEqual(old[key]['institution_id'],newer[key]['institution_id'])
        self.assertNotEqual(old[key]['name'],newer[key]['name'])

    def test_broken_shell_pager_duplicate_and_unaccounted_rows_rejected(self):
        for text in ('<html><body>Loading...</body></html>',self.html[:-15],self.html.replace('Mixed','Other'),
                     self.html.replace('/second','/first'),self.html.replace('<div id="scope">','<div id="scope"><nav>Next</nav>'),
                     self.html.replace('</head>','<link rel="next" href="?page=2"></head>'),
                     self.html.replace('href="/second"','href href="/other"'),self.html.replace('Court B</a>','Court B</a>plain row'),
                     self.html.replace('href="/second"','href="https://[broken"')):
            with self.subTest(text=text[-70:]), self.assertRaises(ListingError):
                enumerate_listing(text,self.p)

    def test_template_or_menu_copy_cannot_replace_the_actual_listing(self):
        for tag in ('nav','template','aside','div role="menu"','div hidden'):
            wrapper=tag.split()[0]
            text=self.html.replace('<div id="scope">','<'+tag+'><div id="scope">').replace('</body>','</'+wrapper+'></body>')
            with self.subTest(tag=tag), self.assertRaises(ListingError):
                enumerate_listing(text,self.p)

    def test_mixed_section_does_not_make_accounts_court_a_house(self):
        p = policies()['mg-structure']
        p = {**p,'root':{'id':'scope'},'title':'Directory','groups':{'Legislativo':[]}}
        source = fixture_html([('/instituicao_unidade/a','Assembléia Legislativa'),('/instituicao_unidade/tce','Tribunal de Contas')]).replace('Mixed','Legislativo')
        rows = enumerate_listing(source,p)
        self.assertEqual({r['name']:r['families'] for r in rows},{'Assembléia Legislativa':['legislative_house'],'Tribunal de Contas':['accounts_court']})

    def test_interlegis_examples_may_include_municipal_legislatures(self):
        p=policies()['interlegis-federal-examples']
        text=(f'<html><head><title>{p["title"]}</title></head><body><h3>{p["section_title"]}</h3>'
              '<div><div id="_mcePaste"><ul><li><p><strong>Câmara Municipal de Exemplo:</strong>'
              '<a href="http://exemplo.leg.br/">exemplo.leg.br</a></p></li></ul></div></div></body></html>')
        row,=enumerate_listing(text,p)
        self.assertEqual((p['territory_kind'],row['families']),('national_mixed',['legislative_house']))
        self.assertNotIn('government_level',row)

    def test_unmatched_and_ambiguous_subtypes_do_not_prove_absence(self):
        rows = enumerate_listing(fixture_html([('/first','Unknown unit')]),self.p)
        self.assertEqual(family_report(self.p,rows,'observed',{})['court']['status'],'unresolved_classification')
        p = policies()['bh-structure']
        mixed = [{'source_group':'Empresas e Autarquias','families':['indirect_employer']}]
        result = family_report(p,mixed,'observed',{})
        self.assertEqual(result['company']['status'],'unresolved_classification')
        self.assertEqual(result['indirect_employer']['last_observed_count'],1)
        self.assertEqual(result['legislative_house']['status'],'missing_from_listing')
        self.assertEqual(result['court']['status'],'inapplicable')
        self.assertEqual(result['accounts_court']['status'],'unassessed')

    def test_candidate_seed_does_not_cover_missing_directory_membership(self):
        p = policies()['bh-structure']
        result = family_report(p,[{'source_group':'Prefeito','families':['mayor_office']}],'observed',
                               {'prefeitura':[{'status':'site_owner_candidate'}]})
        self.assertEqual(result['prefeitura']['status'],'missing_from_listing')
        self.assertEqual(result['prefeitura']['comparison_seeds'],[{'status':'site_owner_candidate'}])

    def test_hard_network_timeout_stages_partial_output_then_returns_failure_packet(self):
        def stalled(command, **kwargs):
            Path(command[-1]).write_bytes(b'partial')
            raise subprocess.TimeoutExpired(command,kwargs['timeout'])
        with tempfile.TemporaryDirectory() as temp, patch('subprocess.run',side_effect=stalled):
            dest=Path(temp)/'operator.json'
            bounded_capture(self.p,Path(temp),dest)
            packet=read_packet(dest)
            self.assertEqual(packet['outcome'],'capture_timeout')
            self.assertIsNone(unpack(packet,self.p)[0])
            with self.assertRaises(FileExistsError):
                bounded_capture(self.p,Path(temp),dest)

    def test_replay_requires_exact_origin_policy_time_hash_and_complete_envelope(self):
        original = fixture_packet(self.p,self.html,datetime.now(timezone.utc)-timedelta(seconds=5))
        self.assertEqual(unpack(original,self.p)[0],self.html.encode())
        for key,value in [('sha256','a'*64),('raw_base64','!'),('source_key','other'),('retrieved_at','stale'),
                          ('url','https://other.example.gov.br/')]:
            packet=deepcopy(original);packet['document'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError): unpack(packet,self.p)
        for key,value in [('policy_digest','wrong'),('schema_version',True),('started_at','2000-01-01T00:00:00+00:00')]:
            packet={**original,key:value}
            with self.subTest(key=key),self.assertRaises(ValueError): unpack(packet,self.p)


if __name__ == '__main__':
    unittest.main()
