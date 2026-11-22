"""Exercise a registered event's next daily window on PostgreSQL."""
from datetime import date
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import uuid4

import psycopg

from rebuild.blind.test_handoff import EVENT, NOTICE, POLICY, ROOT, receipt
from rebuild.catalog.act_delivery import publish_act
from rebuild.events.test_act_snapshots import evidence
from rebuild.evidence.spool import replay_spool
from rebuild.institutions.source import canonical, digest
from rebuild.listings.notice_event_recheck import advance, register


@skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class EventRecheckTests(TestCase):
    def setUp(self):
        self.connection = self.enterContext(psycopg.connect(
            os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True))
        self.opening = evidence('7/2026', stage='edital_published',
                                issuer='institution:'+digest(uuid4().bytes))
        self.opening['identity']['kind'] = 'edital'
        self.source = self.opening['source']

    def test_rechecks_event_without_new_diario_and_replays(self):
        opening_url, notice_url = ROOT+'opening.pdf', ROOT+'notice.pdf'
        # Database tests share a schema. A unique original keeps this fixture's parent unambiguous.
        opening_pdf = b'%PDF-1.4 ' + uuid4().hex.encode() + b'\n%%EOF'
        self.source.update(url=opening_url, document_digest=digest(opening_pdf))
        first = publish_act(self.connection, self.opening)
        work = Path(self.enterContext(TemporaryDirectory()))
        anchor = {**NOTICE, 'locator':{**NOTICE['locator'], 'source_id':'official-test-root', 'lane':'mg_state'}}
        ref = {'url':opening_url, 'listing_url':EVENT}
        (work/'handoff.json').write_bytes(canonical({'reports':[
            {'notice':anchor, 'parent_opening_referrals':[ref]}]}))
        settled = {'attempts':[{'status':'published','opening_url':opening_url,
                               'event_url':EVENT,'contest_id':first['contest_id']}]}
        register(self.connection, 'official-test-root', work, settled)
        register(self.connection, 'official-test-root', work, settled)
        pages = {ROOT:'<a href="edicao">Concurso Público 007/2026</a>',
                 EVENT:'<li>01/07/2026 <a href="opening.pdf">Edital Nº 7/2026</a></li>'
                       '<li>18/11/2026 <a href="notice.pdf">Lista definitiva</a></li>',
                 opening_url:opening_pdf, notice_url:b'%PDF-1.4 notice\n%%EOF'}
        requested = []

        def fetch(url, _allowed, _deadline, **_options):
            requested.append(url)
            raw = pages[url]
            result = receipt(url, raw, 'application/pdf' if isinstance(raw, bytes) else 'text/html')
            if isinstance(raw, bytes) and _options['stream_pdf']:
                del result['raw']
                result.update(pdf_spool=replay_spool(raw,_deadline,_options['max_bytes']), transport_bytes=len(raw))
            return result

        args = (work, POLICY)
        outcome = advance(self.connection, 'official-test-root', (date(2026,11,18),)*2, *args, fetcher=fetch)
        self.assertIn('attempts', outcome, outcome)
        self.assertIn('notices', outcome['attempts'][0], outcome)
        self.assertEqual(outcome['attempts'][0]['notices'][0]['status'], 'queued')
        self.assertNotIn(NOTICE['url'], requested)
        self.assertIsNone(advance(self.connection, 'official-test-root', (date(2026,11,18),)*2,
                                   *args, fetcher=fetch))
        replay = advance(self.connection, 'official-test-root', (date(2026,11,18),date(2026,11,19)),
                         *args, fetcher=fetch)
        self.assertEqual(replay['attempts'][0]['notices'][0]['status'], 'replayed')
        self.assertEqual(replay['attempts'][0]['notices'][0]['revision'], 2)
