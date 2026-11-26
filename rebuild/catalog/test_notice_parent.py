"""Check bounded opening resolution against the real catalog and PostgreSQL fixtures."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

import psycopg

from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.daily_notice_delivery import deliver_handoff
from rebuild.catalog.notice_delivery import publish_reviewed_notices
from rebuild.catalog.notice_handoff_links import verify_handoff_links
from rebuild.catalog.notice_parent import resolve_reviewed_parent
from rebuild.events.test_act_snapshots import evidence
from rebuild.institutions.source import digest


@unittest.skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class NoticeParentTests(unittest.TestCase):
    def setUp(self):
        self.connection = self.enterContext(psycopg.connect(
            os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True))
        # Publication identity includes issuer, title and date; an autocommitted
        # previous run must not already own this fixture's dated notices.
        self.opening = evidence(uuid4().hex, stage='edital_published', issuer='institution:' + digest(uuid4().bytes))
        self.opening['identity']['kind'] = 'edital'
        self.source = self.opening['source']
        self.source['url'] = 'https://example.gov.br/' + uuid4().hex + '.pdf'

    def test_exact_snapshot_resolves_after_finalization_without_reopening(self):
        opening = publish_act(self.connection, self.opening)
        closing = evidence(uuid4().hex, signed='2026-08-11', stage='finalized', refs=[self.opening])
        closing['beneficiary'] = self.opening['beneficiary']
        end = publish_act(self.connection, closing)
        self.assertEqual(end['contest_id'], opening['contest_id'])
        parent = resolve_reviewed_parent(self.connection, self.source['url'], self.source['document_digest'])
        self.assertEqual(parent, {'status':'resolved', 'contest_id':opening['contest_id'],
                                  'opening_identity':self.opening['identity']})
        binding = {**parent, 'verified_notice_links': [{
            'title':'Publish a candidate update', 'published_on':'2026-08-12',
            'source_url':'https://example.gov.br/notice.pdf','sha256':digest(uuid4().bytes),
        }]}
        preview = publish_reviewed_notices(self.connection, binding, self.source['url'],
                                            self.source['document_digest'], dry_run=True)
        self.assertEqual(preview['status'], 'dry_run')
        after_preview, = self.connection.execute('''SELECT max(revision)
            FROM public.dentro_iaia_official_act_snapshot WHERE contest_id=%s''', (opening['contest_id'],)).fetchone()
        self.assertEqual(after_preview, 2)
        published = publish_reviewed_notices(self.connection,binding,self.source['url'],self.source['document_digest'])
        self.assertEqual(published['notices'][0]['contest_id'],opening['contest_id'])
        repeated = publish_reviewed_notices(self.connection,binding,self.source['url'],self.source['document_digest'])
        self.assertEqual(repeated['notices'][0],published['notices'][0] | {'status':'replayed'})
        snapshot, = self.connection.execute("""SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
            WHERE contest_id=%s ORDER BY revision DESC LIMIT 1""", (opening['contest_id'],)).fetchone()
        self.assertEqual(snapshot['lifecycle'], 'finalized')
        self.assertEqual(snapshot['revision'], 3)

    def test_digest_and_unique_parent_are_required(self):
        publish_act(self.connection, self.opening)
        expected = {'status':'held','reason':'opening_not_bound'}
        self.assertEqual(resolve_reviewed_parent(self.connection, self.source['url'], 'a' * 64), expected)
        other = evidence(uuid4().hex, stage='edital_published')
        other['identity']['kind'] = 'edital'
        other['source'] = dict(self.source)
        publish_act(self.connection, other)
        self.assertEqual(resolve_reviewed_parent(self.connection, self.source['url'], self.source['document_digest']),
                         {'status':'held','reason':'opening_binding_ambiguous'})


    def test_notice_requires_exact_same_listing_and_body(self):
        opening_pdf = b'%PDF-1.4 opening\n%%EOF'
        self.opening['identity']['identifier'] = '7/2026'
        self.source['document_digest'] = digest(opening_pdf)
        publish_act(self.connection, self.opening)
        handoff = Path(self.enterContext(TemporaryDirectory()))
        directory = handoff / 'blobs'
        directory.mkdir()
        listing = 'https://example.gov.br/event'
        notice = 'https://example.gov.br/progress.pdf'
        policy = {'version':1, 'scopes':[{'id':'authority','url':'https://example.gov.br/','kind':'institution'}],
                  'edges':[]}
        landing = listing + '/opening'
        html = (f'<div class="docman_document" itemtype="https://schema.org/CreativeWork">'
                f'<a href="{landing}"><span itemprop="name">Edital Nº 7/2026</span></a>'
                f'<time itemprop="datePublished" datetime="2026-07-01">01/07/2026</time>'
                f'<a data-id="7" href="{self.source["url"]}">Baixar</a></div>'
                f'<li>02/07/2026 <a href="{notice}">Lista preliminar</a></li>').encode()
        (directory / digest(html)).write_bytes(html)
        body = b'%PDF-1.4 notice\n%%EOF'
        (directory / digest(body)).write_bytes(body)
        proof = {'listing_url':listing, 'listing_sha256':digest(html),
                 'kind':'opening_referral', 'url':landing,
                 'published_on':'2026-07-01', 'declared_identifier':'7/2026'}
        candidate = {'official_url':notice, 'publication_id':'r1', 'publication_date':'2026-07-02',
                     'listing_origins':[{'listing_url':listing,'listing_sha256':digest(html),
                                         'listing_row':'02/07/2026 Lista preliminar','official_url':notice}],
                     'attachments':[{'status':'acquired','url':notice,'sha256':digest(body)}]}
        result = verify_handoff_links(self.connection,directory,policy,proof,opening_pdf,[candidate,candidate],
                                      opening_pdf_url=self.source['url'])
        self.assertEqual(result['verified_notice_links'],
                         [{'source_url':notice,'published_on':'2026-07-02','sha256':digest(body),'title':'Lista preliminar'}])
        invalid = candidate | {'publication_date':'2026-07-03'}
        self.assertEqual(verify_handoff_links(self.connection,directory,policy,proof,opening_pdf,[invalid],
                                             opening_pdf_url=self.source['url'])[
            'verified_notice_links'], [])
        (handoff / 'handoff.json').write_text(json.dumps({'reports':[{'parent_opening_referrals':[proof]}]}))
        (handoff / 'candidates.jsonl').write_text(json.dumps(candidate))

        def fetch(url, allowed, _deadline, **options):
            self.assertEqual((url, allowed), (self.source['url'], [self.source['url']]))
            self.assertEqual(options['redirects'], 'direct')
            return {'requested_url':url, 'url':url, 'hops':[{'url':url,'status':200}],
                    'raw':opening_pdf, 'sha256':digest(opening_pdf), 'content_type':'application/pdf'}

        result = deliver_handoff(self.connection, handoff, policy, fetcher=fetch)
        self.assertEqual(result['attempts'][0]['notices'][0]['status'], 'queued')
        self.assertEqual(result['attempts'][0]['opening_url'], landing)
        repeated = deliver_handoff(self.connection, handoff, policy, fetcher=fetch)
        self.assertEqual(repeated['attempts'][0]['notices'][0]['status'], 'replayed')
        current = repeated['attempts'][0]
        renamed = {**current, 'status':'resolved', 'opening_identity':self.opening['identity'],
                   'verified_notice_links':[{'source_url':notice, 'published_on':'2026-07-02',
                                             'sha256':digest(body), 'title':'Renamed listing caption'}]}
        output = publish_reviewed_notices(self.connection, renamed, self.source['url'], digest(opening_pdf))
        self.assertEqual(output['notices'][0]['status'], 'already_present')
