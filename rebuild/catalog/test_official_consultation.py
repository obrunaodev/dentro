"""Exercise offline questions against the same PostgreSQL authority as the public reader."""

from functools import partial
import asyncio
import os
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from rebuild.catalog.consultation_evidence import scope_digest, search
from rebuild.catalog.official_consultation import consult
from rebuild.catalog.official_reader import _page
from rebuild.accounts.router import body
from starlette.requests import Request
from psycopg.types.json import Jsonb
from rebuild.catalog import test_official_reader


class ArchivedQuestionTests(TestCase):
    def setUp(self):
        self.archive = test_official_reader.OfficialReaderTests()
        self.addCleanup(self.archive.doCleanups)
        self.archive.setUp()
        self.db = self.archive.connection
        self.stored = partial(search, self.db)

    def replace_official_bytes(self):
        checksum = uuid4().hex + uuid4().hex
        self.db.execute('INSERT INTO dentro_iaia_dossier_body VALUES (%s,100)', (checksum,))
        self.archive._observe(2, checksum)

    def query(self, question):
        contest = self.archive.contest
        snapshot, = self.db.execute('SELECT snapshot FROM dentro_iaia_official_act_snapshot '
                                    'WHERE contest_id=%s ORDER BY revision DESC LIMIT 1', (contest,)).fetchone()
        return {'contest': contest, 'revision': snapshot['revision'], 'scope': scope_digest(snapshot), 'question': question}

    def test_offline_answer_matches_the_retained_reader_page(self):
        request = self.query('Quais são as vagas de TI?')
        with patch('socket.socket.connect', side_effect=AssertionError('publisher offline')):
            answer = consult(request, self.stored)
            citation, = answer['citations']
            _state, _total, page = _page(self.db, self.archive.query | {'page': citation['page']})
        self.assertEqual(answer['mode'], 'excerpts')
        self.assertEqual(citation['digest'], self.archive.checksum)
        self.assertEqual(citation['quote'], page.decode()[citation['offset']:])

    def test_foreign_contests_unverified_pages_and_superseded_versions_are_withheld(self):
        self.assertEqual(self.stored(self.query('OCR candidato Trecho rejeitado'))['citations'], [])
        query = self.query('Vagas')
        self.assertEqual(self.stored(query | {'contest': str(uuid4())})['mode'], 'changed')
        self.assertEqual(self.stored(query | {'scope': 'a' * 64})['mode'], 'changed')
        self.replace_official_bytes()
        self.assertEqual(self.stored(query)['citations'], [])

    def test_interrupted_source_recheck_labels_the_last_verified_citation(self):
        self.archive._observe(2, None)
        cite, = self.stored(self.query('Vagas'))['citations']
        self.assertEqual((cite['digest'], cite['verification']), (self.archive.checksum, 'last_verified'))

    def test_whole_gazette_origin_does_not_supply_adjoining_act(self):
        url, digest = self.archive.url, self.archive.checksum
        self.db.execute("UPDATE dentro_iaia_dossier_queue SET state='pending' WHERE contest_id=%s", (self.archive.contest,))
        self.db.execute('INSERT INTO dentro_iaia_dossier_inventory_origin VALUES (%s,1,1,%s,%s)',
                        (self.archive.contest,url,digest))
        self.db.execute("UPDATE dentro_iaia_dossier_extraction_unit SET text_content=%s WHERE content_digest=%s AND unit=1",
                        ('Edital 10/2026.\nAto de outra instituição. Gratificação extraordinária.',digest))
        self.assertEqual(self.stored(self.query('gratificação'))['citations'], [])
        self.assertEqual(self.stored(self.query('Edital'))['citations'], [])

    def test_same_edition_bytes_with_distinct_acts_held_even_on_event_page(self):
        self.db.execute("""UPDATE dentro_iaia_official_act_snapshot SET snapshot=jsonb_set(snapshot,'{acts}',
            snapshot->'acts' || jsonb_build_array(jsonb_set(snapshot->'acts'->0,'{identity,identifier}','"2/2026"')))
            WHERE contest_id=%s""", (self.archive.contest,))
        self.assertEqual(self.stored(self.query('Vagas'))['citations'], [])

    def test_matching_annex_window_at_end_of_page_keeps_its_exact_locator(self):
        checksum = uuid4().hex + uuid4().hex
        text = 'Introdução geral. ' * 170 + 'Lotação em Macapá para a especialidade.'
        self.db.execute('INSERT INTO dentro_iaia_dossier_body VALUES (%s,%s)', (checksum, len(text.encode())))
        self.db.execute("""INSERT INTO dentro_iaia_dossier_extraction_document(content_digest,format,state,unit_count)
            VALUES (%s,'pdf','ready',1)""", (checksum,))
        self.db.execute("""INSERT INTO dentro_iaia_dossier_extraction_unit(content_digest,unit,state,text_content,decision)
            VALUES (%s,1,'indexed',%s,'{"literal_verified":true}')""", (checksum, text))
        self.db.execute("""INSERT INTO dentro_iaia_dossier_inventory_attachment
            (contest_id,generation,observation,tab,page,ordinal,source_url,listing,content_digest,state)
            VALUES (%s,1,1,'edital',1,2,'https://banca.invalid/anexo','{"title":"Anexo de lotação"}',%s,'acquired')""",
                        (self.archive.contest, checksum))
        cite, = self.stored(self.query('Macapá'))['citations']
        self.assertRegex(cite['attachment'], r'^[0-9a-f]{64}$')
        self.assertEqual(cite['title'], 'Anexo de lotação')
        self.assertEqual(text[cite['offset']:cite['offset'] + len(cite['quote'])], cite['quote'])
        self.assertIn('Macapá', cite['quote'])

    def test_standalone_attested_pdf_stays_consultable_without_an_event(self):
        self.db.execute("UPDATE dentro_iaia_dossier_queue SET state='pending' WHERE contest_id=%s", (self.archive.contest,))
        self.db.execute('INSERT INTO dentro_iaia_dossier_inventory_origin VALUES (%s,1,1,%s,%s)',
                        (self.archive.contest,self.archive.url,self.archive.checksum))
        self.db.execute("""UPDATE dentro_iaia_official_act_snapshot SET snapshot=jsonb_set(snapshot,'{acts,0,facts}',
            '{"dou_listing_url":"https://gazette.invalid/independent-listing"}') WHERE contest_id=%s""",
                        (self.archive.contest,))
        self.assertEqual(self.stored(self.query('Vagas'))['citations'][0]['quote'], 'Vagas de TI')

    def test_pay_question_prefers_a_role_amount_over_social_declaration_or_syllabus(self):
        for page, text in [(1,'O comprovante é obrigatório.'), (2,'Declarar a remuneração dos familiares residentes.'),
                           (3,'Programa: Administração e remuneração.'), (4,'FUNÇÃO: arquivista. SALÁRIO BASE: R$ 4.300,00.')]:
            self.db.execute("""UPDATE dentro_iaia_dossier_extraction_unit SET state='indexed',text_content=%s,
                decision='{"literal_verified":true}' WHERE content_digest=%s AND unit=%s""",
                            (text, self.archive.checksum, page))
        result = self.stored(self.query('Qual é a remuneração?'))
        self.assertEqual(result['citations'][0]['page'], 4)
        self.assertNotIn(1, [item['page'] for item in result['citations']])
        self.assertIn('R$ 4.300,00', result['citations'][0]['quote'])

    def test_vacancy_table_requires_exact_signed_parent_and_operative_proof(self):
        checksum = uuid4().hex + uuid4().hex
        source = {'document_digest': checksum, 'url': 'https://banca.invalid/quadro.pdf'}
        self.db.execute('INSERT INTO dentro_iaia_dossier_body VALUES (%s,100)', (checksum,))
        self.db.execute('INSERT INTO dentro_iaia_dossier_inventory_origin VALUES (%s,1,1,%s,%s)',
                        (self.archive.contest, source['url'], checksum))
        self.db.execute("""INSERT INTO dentro_iaia_dossier_extraction_document(content_digest,format,state,unit_count)
            VALUES (%s,'pdf','ready',1)""", (checksum,))
        self.db.execute("""INSERT INTO dentro_iaia_dossier_extraction_unit(content_digest,unit,state,text_content,decision)
            VALUES (%s,1,'indexed','Lotação de biólogo em Anápolis.','{"literal_verified":true}')""", (checksum,))
        table = {'identity': self.archive.identity | {'kind': 'vacancy_table'}, 'source': source,
                 'lifecycle': None, 'facts': {'vacancy_table_operation': 'consolidated'}}
        row, = self.db.execute('SELECT snapshot FROM dentro_iaia_official_act_snapshot WHERE contest_id=%s',
                               (self.archive.contest,)).fetchone()
        for refs, expected in [([], False), ([self.archive.identity | {'identifier': 'outra'}], False),
                               ([self.archive.identity], True)]:
            snapshot = row | {'acts': [*row['acts'], table | {'references': refs}]}
            self.db.execute('UPDATE dentro_iaia_official_act_snapshot SET snapshot=%s WHERE contest_id=%s',
                            (Jsonb(snapshot), self.archive.contest))
            self.assertEqual(bool(self.stored(self.query('Anápolis'))['citations']), expected)

    def test_local_model_requires_a_verbatim_citation_and_current_validation(self):
        query = self.query('Vagas de TI')
        self.assertEqual(consult(query,self.stored,lambda *_: 'Vagas de TI')['mode'], 'qwen')
        self.assertEqual(consult(query,self.stored,lambda *_: 'another contest')['mode'], 'excerpts')

        def revoke(*_):
            self.replace_official_bytes()
            return 'Vagas de TI'

        self.assertEqual(consult(query,self.stored,revoke)['citations'], [])

class BrowserOriginTests(TestCase):
    def read(self, origin, *, public=False):
        scope = {'type': 'http', 'headers': [(b'origin', origin.encode()), (b'content-type', b'application/json')]}
        async def receive():
            return {'type': 'http.request', 'body': b'{"question":"vagas"}'}
        return asyncio.run(body(Request(scope, receive), public_loopback=public))

    def test_only_public_questions_accept_equivalent_localhost_at_same_port(self):
        with patch.dict(os.environ, APP_MODE='local', APP_ORIGIN='http://localhost:18129'):
            self.assertEqual(self.read('http://127.0.0.1:18129', public=True)['question'], 'vagas')
            for origin, public in [('http://127.0.0.1:18129', False), ('http://127.0.0.1:18128', True),
                                   ('https://127.0.0.1:18129', True), ('http://example.com:18129', True)]:
                with self.subTest(origin=origin), self.assertRaises(PermissionError):
                    self.read(origin, public=public)
