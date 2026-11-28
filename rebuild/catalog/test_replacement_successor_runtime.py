"""Exercise exact reviewed replacement renewal against a disposable retained PostgreSQL fixture."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
from unittest import TestCase, skipUnless

from psycopg import Connection
from psycopg.types.json import Jsonb

from rebuild.extraction.queue import StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.listings.daily_store import claim, enroll, finish
from rebuild.institutions.sync import connect
from rebuild.listings.store import open_scan
from rebuild.catalog.daily_updates import reconcile_once
from rebuild.catalog.replacement_publisher import enqueue_replacement, reconcile_replacement
from rebuild.catalog.replacement_row_store import renew_replacement_row, with_replacement_row



def selection_connection(protocol):
    """Return the stored candidates just as a different connection settles a later job."""
    class ConcurrentSettlement(Connection):
        def execute(self, query, *args, **kwargs):
            result = super().execute(query,*args,**kwargs)
            if 'ORDER BY observation_day DESC LIMIT 1' in query:
                protocol()
            return result

    return ConcurrentSettlement.connect(os.environ['DATABASE_DSN'],autocommit=True,
        password=Path(os.environ['DATABASE_PASSWORD_FILE']).read_text().strip())


@skipUnless(os.environ.get('DENTRO_REPLACEMENT_SUCCESSOR_TEST')=='1','requires a disposable paired replacement clone')
class ReplacementSuccessorTests(TestCase):
    def setUp(self):
        self.db = self.enterContext(connect())
        if not re.fullmatch(r'dentro-rebuild-b11-fundepsuccessortest[0-9]*-iaia-db-1',self.db.info.host):
            self.skipTest('successor fixtures require the exact isolated database')
        self.anchor,self.nomination,self.original = self.db.execute('''SELECT proof_id,nomination,evidence
            FROM public.dentro_iaia_handoff_replacement_row WHERE reviewed_anchor_id IS NULL''').fetchone()
        self.route = self.original['route']

    def _scan(self, job):
        source,listing,generation,prior = (self.route[key] for key in (
            'source_key','listing_key','route_generation','scan_id'))
        active, = self.db.execute('''SELECT active_inputs FROM public.dentro_iaia_listing_route
            WHERE (source_key,listing_key)=(%s,%s)''',(source,listing)).fetchone()
        revision = 1 + int(digest(canonical(['daily',job.key,job.day.isoformat(),active['revision']])),16)
        scan = open_scan(self.db,source,listing,dict(active,revision=revision),route_generation=generation)
        start = datetime.now(timezone.utc)-timedelta(seconds=2)
        # Replay the retained successful checkpoints as a complete observation
        # fixture. The original live graph's unrelated gaps are still retained.
        with self.db.transaction():
            self.db.execute('''INSERT INTO public.dentro_iaia_listing_page
                (scan_id,page_number,source_url,body_digest,raw_body,items_digest,item_count,
                 terminal,discovery_evidence,public_body_digest)
                SELECT %s,page_number,source_url,body_digest,raw_body,items_digest,item_count,terminal,
                    jsonb_set(jsonb_set(discovery_evidence,'{gaps}','[]'),'{receipt,retrieved_at}',
                              to_jsonb(to_char((%s::timestamptz + page_number*interval '1 millisecond')
                                   AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US') || '+00:00')),
                    public_body_digest FROM public.dentro_iaia_listing_page
                WHERE scan_id=%s AND jsonb_typeof(discovery_evidence->'receipt')='object' ''',(scan,start,prior))
            self.db.execute('''INSERT INTO public.dentro_iaia_listing_item (scan_id,page_number,ordinal,native_id,item)
                SELECT %s,i.page_number,i.ordinal,i.native_id,i.item FROM public.dentro_iaia_listing_item i
                JOIN public.dentro_iaia_listing_page p ON p.scan_id=%s AND p.page_number=i.page_number
                WHERE i.scan_id=%s''',(scan,scan,prior))
            self.db.execute('''INSERT INTO public.dentro_iaia_discovery_candidate (scan_id,publication_id,document)
                SELECT %s,publication_id,document FROM public.dentro_iaia_discovery_candidate WHERE scan_id=%s''',
                (scan,prior))
            self.db.execute('''INSERT INTO public.dentro_iaia_discovery_frontier (scan_id,frontier)
                VALUES (%s,'{"queue":[],"deferred":[]}')''',(scan,))
            page, = self.db.execute('''UPDATE public.dentro_iaia_listing_scan SET terminal=true,
                next_page=(SELECT next_page FROM public.dentro_iaia_listing_scan WHERE scan_id=%s)
                WHERE scan_id=%s RETURNING next_page''',(prior,scan)).fetchone()
        return {'source':source,'listing':listing,'route_generation':generation,'scan_id':scan,
                'next_page':page,'status':'complete_supported_graph'}

    def _edit_receipt(self, scan, url, update):
        page,prior = self.db.execute('''SELECT page_number,discovery_evidence FROM public.dentro_iaia_listing_page
            WHERE scan_id=%s AND source_url=%s AND jsonb_typeof(discovery_evidence->'receipt')='object' ''',
            (scan,url)).fetchone()
        self._write_evidence(scan,page,update(prior))
        return page,prior

    def _write_evidence(self, scan, page, evidence):
        self.db.execute('''UPDATE public.dentro_iaia_listing_page SET discovery_evidence=%s
            WHERE scan_id=%s AND page_number=%s''',(Jsonb(evidence),scan,page))

    def _assert_rejected(self, scan, url, change, reason):
        page,previous = self._edit_receipt(scan,url,change)
        try:
            with self.assertRaisesRegex(StaleWork,reason):
                renew_replacement_row(self.db,self.anchor,lambda *_: self.fail('a stale observation was used'))
        finally:
            self._write_evidence(scan,page,previous)

    def test_incomplete_competing_and_changed_receipts_do_not_restore_the_hold(self):
        first = enqueue_replacement(self.db,self.anchor)
        source,listing = (self.route[key] for key in ('source_key','listing_key'))
        day, = self.db.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
        schedule = enroll(self.db,'handoff',[source,listing],{'source':source,'listing':listing},day-timedelta(days=2))
        job = claim(self.db)
        self.assertEqual(job.key,schedule)
        receipt = self._scan(job)
        scan = receipt['scan_id']
        self.assertTrue(finish(self.db,job,'pending',receipt,datetime.now(timezone.utc)))
        outcome, = reconcile_once(self.db)['references']
        self.assertEqual((outcome['status'],outcome['sequence']),('hold_queued',first['sequence']+1))
        self._set_ready(self.db,schedule)
        self.assertTrue(finish(self.db,claim(self.db),'complete',receipt,None))
        self._assert_competing_and_document_changes(scan)
        self._assert_no_unchecked_root_page(scan)

        self.assertEqual(reconcile_once(self.db)['status'],'cycle_complete')
        self.db.execute("UPDATE public.dentro_iaia_catalog_recheck_cursor SET next_cycle_at='-infinity'")
        restored, = reconcile_once(self.db)['references']
        self.assertEqual((restored['status'],restored['sequence']),('revision_queued',first['sequence']+2))
        child = self._assert_exact_and_replayable(first,scan,restored['sequence'])
        self._assert_newer_receiptless_day_blocks_selection_race(child,schedule)

    def _set_ready(self, connection, schedule):
        connection.execute("UPDATE public.dentro_iaia_source_recheck_schedule SET available_at=clock_timestamp() "
                           "WHERE schedule_key=%s",(schedule,))

    def _assert_no_unchecked_root_page(self, scan):
        source = self.original['sources']['organizer']
        root,event = source['root'],source['event_url']
        next_page = root+'?page=2'
        page,previous = self._edit_receipt(scan,root,lambda evidence: {
            **evidence,'edges':[*evidence['edges'],{'kind':'pagination','url':next_page}]})
        extra = self.db.execute('''INSERT INTO public.dentro_iaia_listing_page
            (scan_id,page_number,source_url,body_digest,items_digest,item_count,terminal,discovery_evidence)
            SELECT scan_id,100,%s,body_digest,items_digest,0,true,jsonb_set(discovery_evidence,'{edges}',%s)
            FROM public.dentro_iaia_listing_page WHERE scan_id=%s AND page_number=%s RETURNING page_number''',
            (next_page,Jsonb([{'kind':'event','url':event+'alternate/','card_heading':source['card_heading']}]),
             scan,page)).fetchone()[0]
        try:
            with self.assertRaisesRegex(StaleWork,'one complete publication list'):
                renew_replacement_row(self.db,self.anchor,lambda *_:self.fail('unchecked second event was accepted'))
        finally:
            self._write_evidence(scan,page,previous)
            self.db.execute('''DELETE FROM public.dentro_iaia_listing_page
                WHERE scan_id=%s AND page_number=%s''',(scan,extra))

    def _assert_newer_receiptless_day_blocks_selection_race(self, child, schedule):
        self._set_ready(self.db,schedule)
        job = claim(self.db)
        receipt = self._scan(job)
        self.assertTrue(finish(self.db,job,'complete',receipt,None))

        def settle_newer():
            with connect() as competitor:
                self._set_ready(competitor,schedule)
                newer = claim(competitor)
                self.assertTrue(finish(competitor,newer,'unavailable',{'reason':'isolated interruption'},None))

        with selection_connection(settle_newer) as connection:
            with self.assertRaisesRegex(StaleWork,'no longer the latest completed'):
                renew_replacement_row(connection,child,lambda *_:self.fail('a superseded daily scan was used'))
        identity, = self.db.execute('''SELECT proof_id FROM public.dentro_iaia_replacement_outbox
            ORDER BY sequence DESC LIMIT 1''').fetchone()
        self.assertEqual(identity,child)

    def _assert_competing_and_document_changes(self, scan):
        old = self.original['result']
        event = self.original['sources']['institution']['event_url']

        def compete(source):
            selected = next(edge for edge in source['edges'] if edge['url']==old['citations']['employer']['source_url'])
            return {**source,'edges':[*source['edges'],{**selected,'url':selected['url']+'&fixture=1','caption':'Novo edital retificador'}]}

        self._assert_rejected(scan,event,compete,'later official publication')
        for name in ('opening','annex','employer','organizer'):
            with self.subTest(document=name):
                citations = old['citations']
                alternate = citations['annex' if name=='employer' else 'employer']['document_digest']
                self._assert_changed_document(scan,citations[name]['source_url'],alternate)
        count, = self.db.execute('''SELECT count(*) FROM public.dentro_iaia_handoff_replacement_row
            WHERE reviewed_anchor_id=%s''',(self.anchor,)).fetchone()
        self.assertEqual(count,0)

    def _assert_changed_document(self, scan, url, alternate):
        page,body,public,evidence = self.db.execute('''SELECT page_number,body_digest,public_body_digest,discovery_evidence
            FROM public.dentro_iaia_listing_page WHERE scan_id=%s AND source_url=%s''',(scan,url)).fetchone()
        changed = {**evidence,'receipt':{**evidence['receipt'],'sha256':alternate}}
        update = '''UPDATE public.dentro_iaia_listing_page SET
            body_digest=%s,public_body_digest=%s,discovery_evidence=%s WHERE scan_id=%s AND page_number=%s'''
        self.db.execute(update,(alternate,alternate,Jsonb(changed),scan,page))
        try:
            with self.assertRaisesRegex(StaleWork,'exact reviewed document'):
                renew_replacement_row(self.db,self.anchor,lambda *_:self.fail('changed PDF was used'))
        finally:
            self.db.execute(update,(body,public,Jsonb(evidence),scan,page))

    def _assert_exact_and_replayable(self, first, scan, sequence):
        child,nomination,evidence = self.db.execute('''SELECT proof_id,nomination,evidence
            FROM public.dentro_iaia_handoff_replacement_row WHERE (reviewed_anchor_id,successor_scan_id)=(%s,%s)''',
            (self.anchor,scan)).fetchone()
        self.assertEqual(nomination,self.nomination)
        self.assertEqual(evidence['renewal']['observation']['scan_id'],scan)
        self.assertEqual(evidence['renewal']['opening']['document_digest'],
                         self.original['result']['citations']['opening']['document_digest'])
        self.assertEqual(self.db.execute('''SELECT nomination,evidence FROM public.dentro_iaia_handoff_replacement_row
            WHERE proof_id=%s''',(self.anchor,)).fetchone(),(self.nomination,self.original))
        restored = enqueue_replacement(self.db,child)
        self.assertEqual(restored['sequence'],sequence)
        self.assertEqual(restored['payload']['effective_scope'],first['payload']['effective_scope'])
        self.assertEqual(reconcile_replacement(self.db,child),{'status':'current'})
        with self.assertRaises(StaleWork):
            with_replacement_row(self.db,self.anchor,lambda *_:self.fail('historical proof was rebound'))
        return child
