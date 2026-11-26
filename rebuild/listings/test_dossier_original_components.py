"""Check immutable proof-bundle originals, real extraction and invalid-source isolation."""

from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

import psycopg

from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.test_availability_wire import opening_snapshot
from rebuild.events.lifecycle_document_scope import is_opening, is_original_document
from rebuild.institutions.source import canonical, digest
from rebuild.listings.dossier_original_archive import _seed, advance, replay
from rebuild.listings.dossier_original_components import components, record
from rebuild.listings.test_dossier_extraction import _pdf
from rebuild.listings.test_dossier_original_archive import _Objects, _offline


def _fixture():
    rows = []
    artifacts = {}
    bodies = []
    for path,media,raw in [('official','text/html',b'<html><body>concurso</body></html>'),
                          ('event','application/json',b'{"evento":"example"}'),
                          ('opening','application/pdf',_pdf(b'BT /F1 12 Tf 50 730 Td (Opening edital) Tj ET'))]:
        url = 'https://example.gov.br/' + path
        checksum = digest(raw)
        rows.append({'requested_url':url,'url':url,'hops':[{'url':url,'status':200}],
                     'sha256':checksum,'content_type':media})
        bodies.append(raw)
        artifacts[checksum] = ['pdf' if path=='opening' else 'retained',len(raw)]
    first = digest(b'first verified printed page')
    composite = digest(canonical([first,rows[0]['sha256']]))
    proof = {'first_page_digest':first,'artifacts':artifacts,
             'evidence':{'document_digest':composite,'registration_source':rows[1]['url'],'receipts':rows}}
    signed = {'url':rows[0]['url'],'document_digest':composite,'proof_id':digest(canonical(proof))}
    return signed,proof,bodies


class OriginalComponentTests(TestCase):
    @skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'isolated PostgreSQL required')
    def test_bounded_replay_resumes_without_moving_worker_cursor(self):
        with (psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as db,
              db.transaction(force_rollback=True)):
            for index in range(10):
                act = opening_snapshot()['acts'][0]
                act['identity']['identifier'] = f'Opening {index}'
                act['source']['document_digest'] = digest(str(index).encode())
                publish_act(db, act)
            db.execute('INSERT INTO dentro_iaia_original_cursor VALUES (TRUE,2)')
            first = replay(db,pages=1)
            self.assertEqual((first['revisions'],first['complete']), (8,False))
            second = replay(db,after=first['after'],through=first['through'],pages=1)
            self.assertEqual((second['revisions'],second['complete']), (2,True))
            self.assertTrue(replay(db)['complete'])
            self.assertEqual(db.execute('SELECT count(*) FROM dentro_iaia_original_acquisition').fetchone(), (10,))
            self.assertEqual(db.execute('SELECT after_sequence FROM dentro_iaia_original_cursor').fetchone(), (2,))

    def test_archive_official_document_kind_independently_of_stage(self):
        for kind in ('edital','edital-sem-data','edital_abertura','anexo_tecnico'):
            with self.subTest(kind=kind):
                act = {'identity':{'kind':kind, 'identifier':'21'}, 'lifecycle':None}
                self.assertFalse(is_opening(act))
                self.assertTrue(is_original_document(act))
        self.assertFalse(is_original_document({'identity':{'kind':'editalicio','identifier':'21'},'lifecycle':None}))

    def test_parented_publication_is_readable_without_opening_or_closing_a_contest(self):
        opening = opening_snapshot()['acts'][0]
        act = {**opening, 'identity': {**opening['identity'], 'kind': 'publicação',
               'identifier': 'Local de provas'}, 'references': [opening['identity']], 'lifecycle': None}
        self.assertTrue(is_original_document(act))
        self.assertFalse(is_opening(act))
        self.assertFalse(is_original_document({**act, 'references': []}))
        self.assertFalse(is_original_document({**act, 'references': [{**opening['identity'], 'kind': 'portaria'}]}))
        self.assertFalse(is_original_document({**act, 'identity': {**act['identity'], 'kind': 'resumo'}}))

    def test_rejects_switched_article_or_altered_proof(self):
        signed,proof,_ = _fixture()
        with self.assertRaisesRegex(ValueError, 'exact signed article'):
            components(signed | {'url':'https://example.gov.br/other'}, proof)
        changed = deepcopy(proof)
        changed['evidence']['receipts'][-1]['sha256'] = '1'*64
        with self.assertRaisesRegex(ValueError, 'identity'):
            components(signed, changed)
        with self.assertRaisesRegex(ValueError, 'authenticated component'):
            components(signed | {'proof_id':digest(canonical(changed))}, changed)

    @skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'isolated PostgreSQL required')
    def test_composite_is_never_requested_and_both_real_files_archive_offline(self):
        signed,proof,bodies = _fixture()
        act = opening_snapshot()['acts'][0]
        act['source'] = signed
        with (psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as db,
              db.transaction(force_rollback=True), TemporaryDirectory() as temp):
            result = publish_act(db, act)
            _seed(db)
            for _ in range(2):
                record(db, result['contest_id'], result['sequence'], signed, proof)
            directory = Path(temp)
            retained = (bodies[0],bodies[-1])
            for raw in retained:
                (directory/digest(raw)).write_bytes(raw)
            objects = _Objects()
            self.assertEqual([advance(db, objects, directory, (directory,), network=_offline) for _ in range(3)],
                             ['archived','archived','idle'])
            self.assertCountEqual(objects.keys(), [digest(raw) for raw in retained])
            self.assertEqual(db.execute("""SELECT state,byte_count FROM dentro_iaia_original_acquisition
                WHERE content_digest=%s""", (signed['document_digest'],)).fetchone(), ('composite',None))
            self.assertCountEqual(db.execute("""SELECT component_role,content_digest FROM dentro_iaia_original_component
                WHERE proof_id=%s""", (signed['proof_id'],)).fetchall(),
                [('gazette_article',digest(bodies[0])),('opening_pdf',digest(bodies[-1]))])
