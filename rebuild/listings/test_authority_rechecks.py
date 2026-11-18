"""Exercise durable discovery from an official annual index on isolated PostgreSQL."""

from datetime import date, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import uuid4

from rebuild.institutions.source import canonical, digest
from rebuild.listings.authority_rechecks import follow
from rebuild.listings.range_store import commit
from rebuild.listings.runner import connect


@skipUnless(os.environ.get('DATABASE_DSN'), 'isolated PostgreSQL candidate required')
class FollowTests(TestCase):
    def test_failed_retry_preserves_positive_and_next_observation_can_recover(self):
        first = date(2024, 2, 6)
        stamp, pending = date(2026, 11, 16), ['first', 'retry', 'deferred']
        url = 'https://www.in.gov.br/web/dou/-/example-113'
        record = {'url':url,'document_digest':digest(b'act'),'date':first.isoformat()}
        ident = 'sample-' + uuid4().hex
        agency = {'id':ident,'kind':'publication_directory','scope':'federal','branch':'publisher'}
        gazette = agency, 'https://www.in.gov.br/leiturajornal', {'adapter':'dou','hosts':['www.in.gov.br']}
        def network(*_):
            if pending:
                step = pending.pop(0)
                if step != 'first':
                    return {'state':'blocked','gaps':[{'reason':'transport_TimeoutError'}]}
                return {'state':'partial','gaps':[{'stage':'historical_it','url':url}],
                        'official_acts':[{'source':record}]}
            return {'state':'checked','gaps':[], 'official_acts':[{'source':record}]}
        with connect() as con, TemporaryDirectory() as folder:
            def scan(as_of):
                ledger = digest(canonical([ident,as_of.isoformat()]))
                source = {'state':'partial','gaps':[],'gazette_rechecks':[record,record]}
                commit(con,ledger,'authority',as_of,1,digest(b'index'),source)
                commit(con,ledger,'authority',as_of,2,digest(b'index'),{'state':'blocked','gaps':[{'reason':'timeout'}]})
                return follow(con,'authority',ledger,(as_of,as_of),gazette,Path(folder),network,uuid4().hex)
            self.assertEqual(scan(stamp)['state'],'pending')
            second = scan(stamp)
            self.assertEqual((second['state'],second['missing_originals'],second['history_pending']),('incomplete',[],[url]))
            next_day = stamp + timedelta(days=1)
            self.assertEqual(scan(next_day)['state'],'pending')
            done = scan(next_day)
            self.assertEqual((done['state'],done['edition_days'],done['checked']),('complete',1,1))
            self.assertEqual(scan(next_day)['state'],'complete')
