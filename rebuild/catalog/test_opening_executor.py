"""Exercise signed archive selection against a real migrated source registry."""

import os
import unittest
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from rebuild.catalog.official_archive import _resolve
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.core.encoding import canonical, digest
from rebuild.delivery.contract import digest as wire_digest


@unittest.skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated PostgreSQL required')
class OpeningExecutorTests(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True))
        self.enterContext(self.db.transaction(force_rollback=True))
        self.contest = str(uuid4())
        self.source = {'url': 'https://diario.gov.br/abertura.pdf', 'document_digest': uuid4().hex + uuid4().hex, 'proof_id': '4' * 64}
        self.scope = 'municipal:legislative:42:4200000'
        issuer = 'institution:' + '3' * 64
        identity = {'issuer_id': issuer, 'kind': 'edital', 'identifier': '1.1/2026', 'signed_on': '2026-11-13'}
        beneficiary = {'institution_id': issuer, 'level': 'municipal', 'power': 'legislative',
                       'jurisdiction_uf': '42', 'jurisdiction_city': '4200000'}
        act = {'identity': identity, 'lifecycle': 'edital_published', 'source': self.source, 'beneficiary': beneficiary}
        self.amendment = dict(act, identity=dict(identity, kind='retificacao'), lifecycle=None)
        snapshot = {'contest_id': self.contest, 'revision': 2, 'acts': [act, self.amendment]}
        self.db.execute('INSERT INTO public.dentro_iaia_official_act_snapshot VALUES (%s,2,%s,%s)',
                        (self.contest, wire_digest(snapshot), Jsonb(snapshot)))
        self.query = {'contest': self.contest, 'revision': 2, 'act': act_key(identity),
                      'digest': self.source['document_digest'], 'locator': wire_digest(self.source)}
        self.details = {'name': 'Fundação Modelo', 'cnpj': '01.234.567/0001-20', 'root_url': 'https://banca.org.br/', 'page': 1}
        self.event = self.details['root_url'] + 'concursos/15'

    def register(self, *, scope=None, event=None, changes=None, corrupt=False):
        event = event or self.event
        chain = [{'url': self.source['url'], 'sha256': self.query['digest']},
                 {'url': self.details['root_url'], 'sha256': '5' * 64}, {'url': event, 'sha256': '6' * 64},
                 {'url': event + '/consolidado.pdf', 'sha256': '7' * 64}]
        proof = {'opening_executor': self.details, 'official_chain': chain, 'organizer_evidence_sha256': '6' * 64,
                 'contest_id': self.contest, 'opening_sha256': self.query['digest'], 'opening_url': self.source['url']}
        proof.update(changes or {})
        self.db.execute('INSERT INTO public.dentro_iaia_official_source_history'
                        " (scope,kind,route_key,evidence_sha256,observed_on,url,evidence) VALUES (%s,'banca',%s,%s,current_date,%s,%s)",
                        (scope or self.scope, str(uuid4()), '0' * 64 if corrupt else digest(canonical(proof)), event, Jsonb(proof)))

    def test_requires_same_contest_scope_source_page_event_and_revision(self):
        for changed in ({'contest_id': str(uuid4())}, {'opening_sha256': 'b' * 64}, {'opening_url': self.source['url'] + '2'}):
            self.register(changes=changed)
        self.register(scope='municipal:executive:42:4200000')
        self.assertEqual(_resolve(self.db, 'executor', self.query), {'executor': None})
        self.register()
        expected = {'name': self.details['name'], 'event_url': self.event, 'page': 1, 'version': self.query['digest']}
        self.assertEqual(_resolve(self.db, 'executor', self.query), {'executor': expected})
        for changed in ({'revision': 1}, {'act': 'f' * 64}, {'locator': '0' * 64}, {'digest': '0' * 64}):
            self.assertIsNone(_resolve(self.db, 'executor', self.query | changed))
        self.assertEqual(_resolve(self.db, 'executor', self.query | {'act': act_key(self.amendment['identity'])}), {'executor': None})
        self.register(event=self.event + '-outro')
        self.assertEqual(_resolve(self.db, 'executor', self.query), {'executor': None})

    def test_requires_exact_registry_receipt_and_retained_referral_chain(self):
        self.register(corrupt=True)
        self.assertEqual(_resolve(self.db, 'executor', self.query), {'executor': None})
        for changes in ({'official_chain': []}, {'organizer_evidence_sha256': '8' * 64}, {'opening_executor': None}):
            self.register(changes=changes)
            self.assertEqual(_resolve(self.db, 'executor', self.query), {'executor': None})

    def test_two_distinct_executors_on_the_same_immutable_opening_are_withheld(self):
        self.register()
        self.register(changes={'opening_executor': dict(self.details, name='Outro executor')})
        self.assertEqual(_resolve(self.db, 'executor', self.query), {'executor': None})

    def test_cited_page_follows_the_verified_pdf_and_its_known_length(self):
        self.details['page'] = 3
        self.register()
        self.assertEqual(_resolve(self.db, 'executor', self.query)['executor']['page'], 3)
        checksum = self.source['document_digest']
        self.db.execute('INSERT INTO public.dentro_iaia_dossier_body VALUES (%s,128)', (checksum,))
        self.db.execute("""INSERT INTO public.dentro_iaia_dossier_extraction_document
            (content_digest,format,state,unit_count) VALUES (%s,'pdf','ready',2)""", (checksum,))
        self.assertEqual(_resolve(self.db, 'executor', self.query), {'executor': None})
