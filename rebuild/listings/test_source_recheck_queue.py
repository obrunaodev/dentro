"""Exercise daily idempotency and stale lease protection in PostgreSQL."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import UUID, uuid4

import psycopg

from rebuild.institutions.source import digest
from rebuild.listings.source_recheck_queue import TABLE, claim, enqueue, settle
from rebuild.listings.source_url_registry import _record


@skipUnless(os.getenv('DENTRO_TEST_DISCOVERY_DSN'),'PostgreSQL discovery fixture required')
class QueueTests(TestCase):
    def test_daily_replay_and_expired_lease(self):
        html = b'<a href="/diario">Diario</a>'
        root = 'https://example.gov.br/index'
        with TemporaryDirectory() as temp, psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN']) as db:
            path = Path(temp)
            (path/digest(html)).write_bytes(html)
            db.execute("""INSERT INTO dentro_iaia_official_source_discovery (scope,kind,requested_on)
                VALUES ('federal:executive:-:-','diario',CURRENT_DATE) ON CONFLICT DO NOTHING""")
            day, = db.execute('SELECT CURRENT_DATE').fetchone()
            _record(db,['federal:executive:-:-'],'orgao',str(uuid4()),day,root,
                    {'root':root,'root_sha256':digest(html)})
            self.assertEqual(enqueue(db),1)
            self.assertEqual(enqueue(db),0)
            job = claim(db)
            self.assertIsNone(claim(db))
            db.execute(f"UPDATE {TABLE} SET available_at=clock_timestamp() WHERE lease=%s",(job['lease'],))
            retry = claim(db)
            self.assertFalse(settle(db,path,UUID(job['lease']),'Diario | https://example.gov.br/diario'))
            self.assertTrue(settle(db,path,UUID(retry['lease']),'Diario | https://example.gov.br/diario'))
            self.assertIsNone(claim(db))
            self.assertEqual(db.execute(f'SELECT attempts,result FROM {TABLE}').fetchone()[0],2)
            self.assertEqual(db.execute(f"SELECT result->>'url' FROM {TABLE}").fetchone()[0],
                             'https://example.gov.br/diario')
            db.rollback()
