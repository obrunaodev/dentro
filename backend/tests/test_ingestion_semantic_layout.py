"""Check bounded layout demand and independently captured physical table continuation."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
import sqlite3
import os
import test_ingestion_contracts as contracts
import unittest

from app.document_quality import POLICY_VERSION
from app.ingestion_page_plan import page_plan
from app.ingestion_role_facts import extract_role_facts
from app.ingestion_semantic_layout import semantic_pages
from app.ingestion_table_continuation import continuation_rows


class SemanticLayoutTest(unittest.TestCase):
    def setUp(self):
        self.pages = json.loads(gzip.decompress((Path(__file__).parent / 'fixtures/ifmg-1077-layout-8-9.json.gz').read_bytes()))
        for page in self.pages:
            page['validation'] = {'accepted': True}

    def test_captured_headerless_table_keeps_real_preceding_header_evidence(self):
        previous, page = self.pages
        rows = continuation_rows(page, previous)
        self.assertTrue(rows)
        self.assertEqual(rows[0]['header_evidence']['page'], 8)
        self.assertIn('Informática', rows[0]['fields']['title'])
        self.assertNotIn('Graduação', rows[0]['fields']['title'])
        self.assertEqual(rows[0]['fields']['workplace'], 'Ouro Branco, Ibirité, Ribeirão das Neves e Itabirito')

    def test_computing_specialties_are_roles_and_requirements_stay_separate(self):
        reference = {'role_terms':['Informática','Tecnologia da Informação'], 'policy':{'generic_role_families':['Analista']}}
        root = Path(__file__).resolve().parents[1]
        cities = json.loads((root / 'reference_data/official_sources.json').read_text())['municipalities']
        municipalities = [city for city in cities if city['state']=='MG']
        document = {'url':'https://official.example.org/notice.pdf','sha256':'a'*64,'pages':[self.pages[1]]}
        roles = extract_role_facts(document,reference,[{'code':'MG','name':'Minas Gerais'}],municipalities,
                                   previous_page=self.pages[0])
        self.assertEqual(len(roles),2)
        self.assertTrue(all(role['is_it'] for role in roles))
        self.assertTrue(all(role['workplaces'][0]['state']=='MG' for role in roles))

    def test_displaced_table_or_intervening_heading_cannot_inherit_headers(self):
        for change in ('edge', 'heading', 'width'):
            previous, page = deepcopy(self.pages)
            if change == 'edge':
                previous['layout']['tables'][-1]['prov'][0]['bbox']['b'] = 200
            elif change == 'heading':
                page['layout']['blocks'].append({'label': 'section_header', 'prov': [{'page_no':9,'bbox':{'b':830}}]})
            else:
                page['layout']['tables'][0]['prov'][0]['bbox']['r'] -= 30
            with self.subTest(change=change):
                self.assertEqual(continuation_rows(page, previous), [])

    def test_layout_demand_does_not_reextract_accepted_native_pages(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE ingestion_pdf_metadata(digest,policy_version,total_pages)')
        db.execute('CREATE TABLE document_page_versions(digest,policy_version,page,stage,validation)')
        digest = 'a' * 64
        db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)',(digest,POLICY_VERSION,10))
        db.executemany('INSERT INTO document_page_versions VALUES (?,?,?,?,?)',
            [(digest,POLICY_VERSION,n,'native','{"accepted":true}') for n in range(1,11)])
        self.assertEqual(page_plan(db,digest)['stage'], 'complete')
        plan = page_plan(db,digest,[8,9])
        self.assertEqual((plan['stage'],plan['first'],plan['count']), ('layout',8,2))

    def test_semantic_request_is_small_and_unambiguous(self):
        self.assertEqual(semantic_pages({'semantic_layout':{'policy':1,'pages':[8,9]}}), [8,9])
        for pages in ([True], [9,8], list(range(1,10)), [0], [8,8]):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                semantic_pages({'semantic_layout':{'policy':1,'pages':pages}})



class SemanticContextRetentionTest(unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository

    def setUp(self):
        import tempfile
        from app.ingestion_routes import set_route
        from app.ingestion_resources import register_resource, record_version
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = self.repository(Path(folder.name)/'test.db')
        for name in ('shared-resources','source:source'):
            set_route(self.repo,name,'v2',0,{'reason':'isolated semantic fixture'})
        with self.repo.connection() as db:
            db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES ('workspace','edition:fixture','{}',0)")
        self.resource = register_resource(self.repo,'source','https://official.example.org/notice.pdf')
        self.document = {'sha256':'a'*64,'archive_key':'source/'+'a'*64,
            'media_type':'application/pdf','url':'https://official.example.org/notice.pdf'}
        record_version(self.repo,self.resource,self.document)
        self.context={'ownership':'container','permission':{'proof':'fixture'}}

    def test_specialty_and_qualification_header_requests_layout(self):
        from app.ingestion_semantic_layout import request_vacancy_layout
        from app.ingestion_work import request_association
        from app.ingestion_storage import transaction
        association = request_association(self.repo, 'workspace', self.resource, 'whole',
            self.context, {'method': 'fixture'}, 'source')
        with transaction(self.repo) as db:
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)',
                       (self.document['sha256'], POLICY_VERSION, 10))
            row = dict(db.execute('SELECT * FROM contest_resources WHERE id=?', (association,)).fetchone())
            page = {'page': 3, '_stage': 'native', 'text': 'ESPECIALIDADE / ÁREA DE   VAGAS\n'
                'SELEÇÃO    QUALIFICAÇÃO EXIGIDA    VAGAS\nCÓDIGO'}
            request_vacancy_layout(db, self.repo, row, self.document, [page], [{'roles': []}])
            current = db.execute('SELECT desired_input FROM contest_resources WHERE id=?', (association,)).fetchone()
        self.assertEqual(json.loads(current['desired_input'])['context']['semantic_layout']['pages'], [3, 4])

    def test_grouped_immediate_vacancy_header_requests_adjacent_layout_despite_role_facts(self):
        from app.ingestion_work import request_association
        from app.ingestion_semantic_layout import request_vacancy_layout
        from app.ingestion_storage import transaction
        association = request_association(self.repo, 'workspace', self.resource, 'whole',
            self.context, {'method': 'fixture'}, 'source')
        with transaction(self.repo) as db:
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)',
                       (self.document['sha256'], POLICY_VERSION, 10))
            row = dict(db.execute('SELECT * FROM contest_resources WHERE id=?', (association,)).fetchone())
            page = {'page': 2, '_stage': 'native', 'text': 'Cargo/especialidade     Lotação     Vagas imediatas\n'
                'Limite de aprovados no concurso'}
            request_vacancy_layout(db, self.repo, row, self.document, [page], [{'roles': [{'id': 'known'}]}])
            current = db.execute('SELECT desired_input FROM contest_resources WHERE id=?', (association,)).fetchone()
        self.assertEqual(json.loads(current['desired_input'])['context']['semantic_layout']['pages'], [2, 3])

    def test_same_producer_refresh_keeps_the_existing_layout_request(self):
        from app.ingestion_work import request_association
        requested={**self.context,'semantic_layout':{'policy':1,'pages':[8,9]}}
        association=request_association(self.repo,'workspace',self.resource,'whole',requested,{'path':'one'},'source')
        request_association(self.repo,'workspace',self.resource,'whole',self.context,{'path':'two'},'source')
        with self.repo.connection() as db:
            row=db.execute('SELECT desired_generation,desired_input FROM contest_resources WHERE id=?',(association,)).fetchone()
        self.assertEqual(row['desired_generation'],1)
        self.assertEqual(json.loads(row['desired_input'])['context']['semantic_layout']['pages'],[8,9])

    def test_unparsed_aligned_vacancy_header_requests_only_adjacent_pages_once(self):
        from app.ingestion_work import request_association, lock_association
        from app.ingestion_semantic_layout import request_vacancy_layout
        from app.ingestion_storage import transaction
        association=request_association(self.repo,'workspace',self.resource,'whole',self.context,{'path':'one'},'source')
        text='Quadro de vagas\nCargo       Escolaridade       Vagas     Localidade\nAnalista     Superior           1         Municipio'
        with transaction(self.repo) as db:
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,?)',('a'*64,POLICY_VERSION,10))
            row=lock_association(db,association)
            for _ in range(2):
                request_vacancy_layout(db,self.repo,row,self.document,
                    [{'page':8,'text':text,'_stage':'native'}],[{'roles':[]}])
            current=db.execute('SELECT desired_generation,desired_input FROM contest_resources WHERE id=?',(association,)).fetchone()
        self.assertEqual(current['desired_generation'],2)
        self.assertEqual(json.loads(current['desired_input'])['context']['semantic_layout']['pages'],[8,9])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class SemanticContextPostgresTest(SemanticContextRetentionTest):
    repository = contracts.IngestionPostgresTest.repository
