import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

import psycopg

from rebuild.listings.municipal_archive_referrals import _targets
from rebuild.listings.national_demand import enqueue
from rebuild.listings.range_http import Response, retain
from rebuild.listings.source_discovery_worker import run_one
from rebuild.listings.source_url_registry import _record, current, reuse_and_queue
from rebuild.listings.test_municipal_archive_referrals import pdf


class TargetTests(TestCase):
    def test_official_referral_variants_require_the_same_tenant_and_query(self):
        target = 'https://archive.example.org/city?section=1'
        portal = 'https://city.example.gov.br/'
        official = 'https://www.archive.example.org/city/?section=1'
        links = [('diario oficial', 'https://archive.example.org/other?section=1'),
                 ('diario oficial', 'https://archive.example.org/city?section=2'), ('archive', official)]
        self.assertEqual(_targets(links, portal, [target], only_target=target), [(official, 'official_portal_referral')])


@skipUnless(os.getenv('DENTRO_TEST_DISCOVERY_DSN'), 'Isolated migrated PostgreSQL required')
class SupplementalTests(TestCase):
    def setUp(self):
        self.db = self.enterContext(psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True))
        self.enterContext(self.db.transaction(force_rollback=True))
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.scope = 'municipal:executive:31:3106200'
        self.peer = 'municipal:legislative:31:3106200'
        self.state = 'https://state.example.gov.br/diario'
        self.target = 'https://journal.example.org/local/'
        self.other = 'https://other.example.org/local/'
        self.portal = 'https://city.example.gov.br/'
        self.bodies = self.work / 'source-discovery-bodies'
        self.bodies.mkdir()
        self.inventory = self.work / 'leads.json.gz'
        self.inventory.write_bytes(gzip.compress(json.dumps({'by_ibge':{'3106200':[self.target]}}).encode()))
        self.today, = self.db.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()

    def admit(self):
        return enqueue(self.db, [(self.scope, 'diario'), (self.scope, 'diario')], archive_inventory=self.inventory)

    def portal_proof(self, href):
        marker = retain(self.bodies, f'<a href="{href}">Diario oficial</a>'.encode())
        _record(self.db, [self.scope], 'orgao', 'scoped-portal', self.today, self.portal,
                {'root':self.portal, 'root_sha256':marker, 'authority':'Prefeitura Municipal de Belo Horizonte',
                 'verification':'official_directory_and_live_portal'})

    def test_primary_and_later_local_journal_both_survive_repeated_enrollment(self):
        self.assertEqual(self.admit(), {'diario':1, 'supplemental_diario':1})
        _record(self.db, [self.scope], 'diario', 'statewide', self.today, self.state, {'root':self.state})
        self.portal_proof(self.target)
        stamp = self.today.strftime('%d/%m/%Y')
        issue = self.target + 'edition.pdf'
        pages = {self.target: Response(self.target, f'<a href="{issue}">Edicao de {stamp}</a>'.encode(),
                                       200, {'content-type':'text/html'}),
                 issue: Response(issue, pdf(['Diario Oficial', 'Prefeitura Municipal de Belo Horizonte', stamp]), 200, {})}
        result = run_one(self.db, self.work, fetcher=lambda url, deadline: pages[url])
        self.assertEqual((result.get('outcome'), result['issues']), ('verified', []))
        self.assertEqual({url for kind,url,_ in current(self.db, self.scope) if kind == 'diario'}, {self.state, self.target})
        self.assertEqual(current(self.db, self.peer), [])
        self.assertEqual(self.admit(), {})
        self.assertEqual(run_one(self.db, self.work)['state'], 'idle')

    def test_unrelated_verified_journal_cannot_settle_an_external_nomination(self):
        _record(self.db, [self.scope], 'diario', 'other', self.today, self.other, {'root':self.other})
        self.portal_proof(self.other)
        self.assertEqual(self.admit(), {'supplemental_diario':1})
        for expected in ('pending','pending','exhausted'):
            result = run_one(self.db, self.work, fetcher=lambda *_: self.fail('Unreferred external URL was fetched'))
            self.assertEqual(result['outcome'], expected)
            self.assertEqual(self.admit(), {})
            self.assertEqual(run_one(self.db, self.work)['state'], 'idle')
            self.db.execute("UPDATE dentro_iaia_supplemental_archive SET next_attempt=clock_timestamp()")
        self.assertEqual(run_one(self.db, self.work)['state'], 'idle')
        self.assertEqual({url for kind,url,_ in current(self.db, self.scope) if kind == 'diario'}, {self.other})

    def test_regular_scope_request_intakes_existing_inventory_only_once(self):
        from rebuild.listings.municipal_archive_referrals import SEEDS
        directory = json.loads(gzip.decompress(SEEDS.read_bytes()))['by_ibge']
        city = next(key for key in directory if key.startswith('31'))
        scope = f'municipal:executive:31:{city}'
        _record(self.db, [scope], 'diario', 'statewide', self.today, self.state, {'root': self.state})
        for _ in range(2):
            _, missing = reuse_and_queue(self.db, scope, self.today)
            self.assertNotIn('diario', missing)
        urls = self.db.execute("SELECT lead_url FROM dentro_iaia_supplemental_archive WHERE scope=%s", (scope,))
        self.assertEqual({row[0] for row in urls}, set(directory[city]))

    def test_last_abandoned_lease_is_terminal_after_it_expires(self):
        from uuid import uuid4
        from rebuild.listings.supplemental_archive import _claim
        _record(self.db, [self.scope], 'diario', 'statewide', self.today, self.state, {'root': self.state})
        self.admit()
        for expected in range(1, 4):
            self.assertEqual(_claim(self.db, uuid4())[2], expected)
            self.assertIsNone(_claim(self.db, uuid4()))
            self.db.execute("UPDATE dentro_iaia_supplemental_archive SET next_attempt=clock_timestamp()")
        self.assertIsNone(_claim(self.db, uuid4()))
        self.assertEqual(self.admit(), {})
        self.assertEqual(self.db.execute("SELECT state,lease,receipt->'issues' FROM dentro_iaia_supplemental_archive"
                                         " WHERE scope=%s", (self.scope,)).fetchone(),
                         ('exhausted', None, ['last_lease_expired']))
