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
    def test_collected_joint_act_waits_for_allocation_without_redownloading(self):
        day, as_of = date(2025, 1, 8), date(2025, 12, 31)
        root = {'id': 'sample-' + uuid4().hex, 'kind': 'publication_directory',
                'scope': 'federal', 'branch': 'publisher'}
        gazette = root, 'https://www.in.gov.br/leiturajornal', {'adapter':'dou','hosts':['www.in.gov.br']}
        joint, single = ({'url':f'https://www.in.gov.br/web/dou/-/portaria-{number}',
                          'document_digest': digest(str(number).encode())} for number in (821,822))
        acquisitions = []
        def network(*_):
            acquisitions.append(day)
            return {'state':'checked','gaps':[], 'official_acts':[{'source':single}],
                    'unallocated_authorizations':[{'type':'multi_beneficiary_authorization','source':joint}]}
        with connect() as con, TemporaryDirectory() as folder:
            for index in range(2):
                stamp = as_of + timedelta(days=index)
                ledger = digest(canonical([root['id'],stamp.isoformat()]))
                candidates = [{**row, 'date':day.isoformat()} for row in (joint,single)]
                commit(con,ledger,'index',stamp,1,digest(b'index'),
                       {'state':'checked','gaps':[],'gazette_rechecks':candidates})
                checked = follow(con,'index',ledger,(stamp,stamp),gazette,Path(folder),network,uuid4().hex)
                self.assertEqual((checked['state'],checked['missing_originals'],checked['allocation_pending']),
                                 ('incomplete',[],[joint['url']]))
            self.assertEqual(acquisitions,[day])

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
