"""Exercise recovery keyset SQL and native proof checks on an empty test database."""
import os
from pathlib import Path
import unittest
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from rebuild.core.encoding import canonical, digest
from rebuild.catalog.legacy_edition_store import recovery_targets
from rebuild.catalog.test_official_wire import _envelope, _reference
from rebuild.delivery.contract import digest as envelope_digest


@unittest.skipUnless(os.environ.get('DENTRO_TEST_EMPTY_PG_DSN'), 'An empty isolated PostgreSQL database is required')
class RecoveryCursorTests(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(psycopg.connect(os.environ['DENTRO_TEST_EMPTY_PG_DSN'], autocommit=True))
        self.enterContext(self.db.transaction(force_rollback=True))
        self.db.execute((Path(__file__).resolve().parents[1] / 'migrations/iaia/0126_legacy_recovery_cursor.sql').read_text())
        self.db.execute('''CREATE TABLE public.dentro_iaia_official_outbox
            (sequence bigint PRIMARY KEY, contest_id uuid, revision bigint, ack jsonb, envelope jsonb, envelope_digest text);
            CREATE TABLE public.dentro_iaia_institution (institution_id text, name text, government_level text, power text);
            CREATE TABLE public.dentro_iaia_official_withdrawal (reference_sequence bigint);
            CREATE TABLE public.dentro_iaia_legacy_edition_recovery (reference_sequence bigint);
            CREATE TABLE public.dentro_iaia_native_candidate
            (candidate_id text PRIMARY KEY, content_digest text, page integer, candidate jsonb)''')
        self.db.execute("INSERT INTO public.dentro_iaia_institution VALUES (%s,'Autarquia','federal','executive')",
                        (_reference()['opening']['issuer_id'],))

    def add_reference(self, sequence, citation, *, mismatched_body=False):
        payload = _reference()
        payload['contest_id'] = str(uuid4())
        words = [{'text': token} for token in citation.split()]
        native = {'words': words, 'sequence': sequence}
        checksum = digest(canonical(native))
        payload['opening']['proof'].update(candidate_id=checksum, start=0, stop=len(words))
        payload['offering']['proof']['candidate_id'] = checksum
        message = dict(_envelope(payload), sequence=sequence, message_id=str(uuid4()))
        self.db.execute('''INSERT INTO public.dentro_iaia_official_outbox VALUES (%s,%s,1,'{}',%s,%s)''',
                        (sequence, payload['contest_id'], Jsonb(message), envelope_digest(message)))
        self.db.execute('INSERT INTO public.dentro_iaia_native_candidate VALUES (%s,%s,1,%s)',
                        (checksum, payload['source']['document_digest'], Jsonb({} if mismatched_body else native)))

    def test_oldest_reference_returns_and_new_records_wait_for_the_next_sweep(self):
        citation = 'Tendo em vista a autorização por meio da Portaria MGI nº 19, de 3 de março de 2024.'
        for sequence in range(1, 34):
            self.add_reference(sequence, citation if sequence in (1, 3, 33) else 'Edital sem autorização citada',
                               mismatched_body=sequence == 3)
        def poll():
            return [row[0] for row in recovery_targets(self.db)]
        self.assertEqual(poll(), [1])
        self.add_reference(34, citation)
        for _ in range(2, 33):
            self.assertEqual(poll(), [])
        self.assertEqual(poll(), [33])
        self.assertEqual(poll(), [1])
        self.db.execute('INSERT INTO public.dentro_iaia_legacy_edition_recovery VALUES (33)')
        for _ in range(2, 33):
            self.assertEqual(poll(), [])
        self.assertEqual(poll(), [34])
