"""Exercise monthly requests, finite cursors and durable listing receipts through production collection."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collectors.date_partitions import monthly_cursor,month_request_context
from collectors.protocols import request_for
from collectors.registry import validate_source,register_targets
from collectors.sources import collect,search_window


def source_definition():
    return {'adapter':'json','label':'Official monthly editions','url':'https://publisher.example.org/journal',
        'allowed_hosts':['publisher.example.org'],'path_prefix':'/journal','jurisdiction':'federal',
        'branch':'executive','role':'gazette','geography':{'jurisdiction':'federal'},
        'config':{'date_partition':'month','request':{'method':'POST','body':{
            'year':'{publication_year}','month':'{publication_month_number}','page':'{page}'}},
            'items_path':'items','fields':{'title':'title','url':'url','published_at':'date'},
            'record_mapping':{'kind':'publication','id_path':'id','end_path':'end'}}}


def response(month,days=(1,),end=True,total=None):
    payload={'items':[{'id':month+'-'+str(day),'title':'Official edition',
        'url':'/journal/'+month+'-'+str(day).zfill(2)+'.pdf','date':month+'-'+str(day).zfill(2)} for day in days],'end':end}
    if total is not None:
        payload['total']=total
    return json.dumps(payload).encode()


class MonthlyTraversalTest(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory=Path(directory.name)
        env=patch.dict(os.environ,{'DENTRO_SOURCE_ARCHIVE':directory.name,'DENTRO_DOWNLOAD_RESERVE_BYTES':'0'})
        env.start()
        self.addCleanup(env.stop)
        self.source=validate_source(source_definition())

    def cursor(self,start='2025-12-15',end='2026-02-10'):
        return {'source':self.source['id'],'start_date':start,'end_date':end,'page':1}

    def run_batch(self,cursor,fetch,page_limit=1):
        register_targets([self.source])
        with patch('collectors.sources.fetch',side_effect=fetch):
            return collect(self.source['id'],search_cursor=cursor,page_limit=page_limit,inventory_only=True,document_limit=0)

    def test_request_rollover_partial_months_and_resume_without_duplicate_requests(self):
        requested=[]
        def fetch(url,**options):
            body=json.loads(options['data'])
            month=body['year']+'-'+body['month'].zfill(2)
            requested.append((month,body['page']))
            return response(month,(1,20) if month!='2026-02' else (1,15))
        cursor=self.cursor()
        found=[]
        for expected in ('2025-12','2026-01','2026-02'):
            result=self.run_batch(cursor,fetch)
            self.assertNotEqual(result['status'],'failed',result)
            found.extend(item['published_at'] for item in result['observations'])
            batch=result['search_batch']
            self.assertEqual(batch['pages'][0]['request_cursor']['publication_month'][:7],expected)
            cursor=json.loads(json.dumps(batch['next_cursor']))
        self.assertIsNone(cursor)
        self.assertTrue(batch['listing_complete'])
        self.assertEqual(requested,[('2025-12','1'),('2026-01','1'),('2026-02','1')])
        self.assertEqual(found,['2025-12-20','2026-01-01','2026-01-20','2026-02-01'])

    def test_five_year_window_has_at_most_61_unique_month_requests(self):
        requested=[]
        def fetch(url,**options):
            body=json.loads(options['data'])
            month=body['year']+'-'+body['month'].zfill(2)
            requested.append(month)
            return response(month,())
        cursor=self.cursor('2021-11-10','2026-11-10')
        for _ in range(61):
            result=self.run_batch(cursor,fetch)
            self.assertNotEqual(result['status'],'failed',result)
            cursor=result['search_batch']['next_cursor']
        self.assertIsNone(cursor)
        self.assertEqual(len(requested),61)
        self.assertEqual(len(set(requested)),61)
        self.assertEqual((requested[0],requested[-1]),('2021-11','2026-11'))

    def test_leap_month_context_clips_to_window_and_respects_year_length(self):
        cursor=self.cursor('2024-02-10','2024-03-05')
        context=month_request_context(cursor)
        self.assertEqual(context['partition_to_date'],'2024-02-29')
        self.assertEqual((context['from_date'],context['to_date']),('2024-02-10','2024-02-29'))
        march=month_request_context({**cursor,'publication_month':'2024-03-01'})
        self.assertEqual((march['from_date'],march['to_date']),('2024-03-01','2024-03-05'))
        ordinary=month_request_context(self.cursor('2025-02-01','2025-02-28'))
        self.assertEqual(ordinary['partition_to_date'],'2025-02-28')

    def test_fixed_or_untyped_month_requests_are_rejected(self):
        for request in ({'body':{'month':9,'year':2025}},{'body':{'year':'{publication_year}'}},{}):
            raw=source_definition()
            raw['config']['request']=request
            with self.subTest(request=request),self.assertRaises(ValueError):
                validate_source(raw)
        raw=source_definition()
        del raw['config']['record_mapping']
        with self.assertRaises(ValueError):
            validate_source(raw)

    def test_unpartitioned_pagination_does_not_gain_a_date_window_requirement(self):
        from collectors.pagination_evidence import advance_evidence
        progress,reason=advance_evidence({'adapter':'json','config':{}},{'page':1},{'count':0},'a'*64,
                                         'https://publisher.example.org/journal',[])
        self.assertIsNone(reason)
        self.assertIsNone(progress['partition'])
        self.assertEqual(progress['rows'],0)

    def test_escaped_keys_user_agent_and_unused_body_cannot_fake_month_binding(self):
        requests=[{'method':'POST','body':{'{publication_month}':'constant'}},
            {'method':'POST','body':{'month':'{{publication_month}}'}},
            {'method':'GET','body':{'month':'{publication_month}'}},
            {'method':'GET','user_agent':'{publication_month}'}]
        for request in requests:
            raw=source_definition();raw['config']['request']=request
            with self.subTest(request=request),self.assertRaisesRegex(ValueError,'bind the current month'):
                validate_source(raw)

    def test_invalid_unbounded_or_outside_cursors_fail_before_fetch(self):
        for changes in ({'start_date':'2026-02-11'},{'start_date':'2020-01-01'},
                {'publication_month':'2025-11-01'},{'publication_month':'2026-03-01'},
                {'publication_month':'2026-01-02'},{'publication_month':'2026-13-01'},
                {'publication_date':'2025-12-15'},{'next_url':'https://publisher.example.org/journal?page=2'},
                {'start_date':'20251215'},{'end_date':'20260210'}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                search_window(self.source,{**self.cursor(),**changes},100)
        with self.assertRaises(ValueError):
            monthly_cursor({'page':1})

    def test_within_month_pagination_uses_post_body_and_resets_next_month(self):
        raw=source_definition()
        raw['config']['pagination']={'page_size':1,'total_path':'total'}
        self.source=validate_source(raw)
        requested=[]
        def fetch(url,**options):
            body=json.loads(options['data']); month=body['year']+'-'+body['month'].zfill(2)
            number=int(body['page']);requested.append((month,number))
            total=2 if month=='2025-12' else 1
            return response(month,(number,),end=number==total,total=total)
        cursor=self.cursor('2025-12-01','2026-01-31')
        for _ in range(3):
            result=self.run_batch(cursor,fetch)
            self.assertIsNone(result['search_batch']['failure'],result)
            cursor=result['search_batch']['next_cursor']
        self.assertIsNone(cursor)
        self.assertEqual(requested,[('2025-12',1),('2025-12',2),('2026-01',1)])

    def test_repeated_page_body_is_still_a_cycle_even_with_different_post_page(self):
        raw=source_definition();raw['config']['pagination']={'page_size':1,'total_path':'total'}
        self.source=validate_source(raw)
        requested=[]
        def fetch(url,**options):
            requested.append(json.loads(options['data'])['page'])
            return response('2025-12',(1,),end=False,total=2)
        result=self.run_batch(self.cursor('2025-12-01','2025-12-31'),fetch,page_limit=2)
        self.assertEqual(requested,['1','2'])
        self.assertEqual(result['search_batch']['blocked'],'publisher_pagination_cycle')
        self.assertFalse(result['search_batch']['listing_complete'])
        self.assertEqual(len(result['observations']),1)

    def test_declared_date_filters_must_honor_clipped_request_bounds(self):
        raw=source_definition()
        raw['config']['request']['body'].update(start='{from_date}',end='{to_date}')
        self.source=validate_source(raw)
        result=self.run_batch(self.cursor(),lambda *args,**kwargs:response('2025-12',(1,20)))
        self.assertEqual(result['search_batch']['blocked'],'publisher_date_filter_mismatch')
        self.assertFalse(result['search_batch']['listing_complete'])
        self.assertEqual(result['search_batch']['next_cursor']['publication_month'],'2025-12-01')
        self.assertEqual([item['published_at'] for item in result['observations']],['2025-12-20'])

    def test_unproven_month_does_not_advance_or_claim_completion(self):
        result=self.run_batch(self.cursor('2025-12-01','2026-01-31'),lambda *args,**kwargs:response('2025-12',(1,),end=False))
        self.assertEqual(result['search_batch']['blocked'],'pagination_unproven')
        self.assertEqual(result['search_batch']['next_cursor']['publication_month'],'2025-12-01')
        self.assertFalse(result['search_batch']['listing_complete'])

    def test_wrong_month_and_missing_dates_are_not_silently_filtered(self):
        for body in (response('2025-11'),json.dumps({'items':[{'id':'missing','title':'edition','url':'/journal/file.pdf','date':None}],'end':True}).encode()):
            with self.subTest(body=body):
                result=self.run_batch(self.cursor(),lambda *args,**kwargs:body)
                self.assertEqual(result['status'],'failed')
                self.assertEqual(result['observations'],[])

    def test_failed_next_month_resumes_that_month_without_refetching_previous(self):
        requested=[]
        def fetch(url,**options):
            body=json.loads(options['data']);month=body['year']+'-'+body['month'].zfill(2)
            requested.append(month)
            if len(requested)==2:
                raise OSError('temporary publisher failure')
            return response(month)
        first=self.run_batch(self.cursor('2025-12-01','2026-01-31'),fetch,page_limit=2)
        self.assertEqual(first['search_batch']['next_cursor']['publication_month'],'2026-01-01')
        self.assertFalse(first['search_batch']['listing_complete'])
        saved=self.directory/'cursor.json'
        saved.write_text(json.dumps(first['search_batch']['next_cursor']))
        second=self.run_batch(json.loads(saved.read_text()),fetch)
        self.assertTrue(second['search_batch']['listing_complete'])
        self.assertEqual(requested,['2025-12','2026-01','2026-01'])

    def test_request_bounds_use_clipped_dates_and_numeric_template_values(self):
        raw=source_definition()
        raw['config']['request']['body'].update(start='{from_date}',end='{to_date}',month2='{publication_month_padded}',month_br='{publication_month_br}',month_dmy='{publication_month_dmy}')
        source=validate_source(raw)
        _,body,_=request_for(source,self.cursor())
        value=json.loads(body)
        self.assertEqual((value['year'],value['month'],value['month2']),('2025','12','12'))
        self.assertEqual((value['start'],value['end']),('2025-12-15','2025-12-31'))
        self.assertEqual((value['month_br'],value['month_dmy']),('01/12/2025','01-12-2025'))


import test_ingestion_contracts as contracts
import test_ingestion_admission as admission


class MonthlyQueueTest(unittest.TestCase):
    repository=contracts.IngestionContractsTest.repository
    setUpBase=contracts.IngestionContractsTest.setUp
    prepare=admission.AdmissionAssertions.prepare

    def setUp(self):
        from app.ingestion_listing import request_listing
        from app.ingestion_registry import validate_reader_result
        from app.ingestion_storage import transaction
        self.setUpBase()
        env=patch.dict(os.environ,{'DENTRO_DOWNLOAD_RESERVE_BYTES':'0'})
        env.start();self.addCleanup(env.stop)
        self.prepare()
        entry=self.registry.get(self.source)
        entry['definition']['config']=source_definition()['config']
        self.registry.revise(entry,entry['revision'],'monthly fixture reader')
        self.entry=self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db,self.entry,{'status':'sample_validated','enumeration_verified':True})
        request_listing(self.repo,self.source,{**self.entry['definition'],'registry_id':self.source},'historical')
        with self.repo.connection() as db:
            target=json.loads(db.execute('SELECT payload FROM ingestion_listing_requests').fetchone()[0])
            self.window=target['window']
        self.requests=[]

    def claim(self):
        from app.job_queue import JobQueue
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET available_at=0 WHERE kind='ingestion_listing' AND state='queued'")
        return JobQueue(self.repo).claim(['ingestion_listing'],lease_seconds=180)

    def fetch(self,url,**options):
        body=json.loads(options['data'])
        month=body['year']+'-'+body['month'].zfill(2)
        self.requests.append(month)
        day=int(self.window['from_date'][-2:]) if month==self.window['from_date'][:7] else 1
        return response(month,(day,))

    def test_full_bounded_window_commits_one_job_per_month_and_complete_receipt_chain(self):
        from app.ingestion_listing import enumerate_listing
        from collectors.catalog_scope import CATALOG_YEARS
        for _ in range(CATALOG_YEARS*12+1):
            job=self.claim()
            self.assertIsNotNone(job)
            with patch('collectors.sources.fetch',side_effect=self.fetch):
                enumerate_listing(self.repo,job)
        self.assertIsNone(self.claim())
        self.assertEqual(len(self.requests),CATALOG_YEARS*12+1)
        self.assertEqual(len(self.requests),len(set(self.requests)))
        with self.repo.connection() as db:
            row=db.execute('SELECT state,desired_generation,applied_generation FROM ingestion_listing_requests').fetchone()
            self.assertEqual(row['state'],'idle')
            self.assertEqual(row['desired_generation'],row['applied_generation'])
            coverage=db.execute('SELECT state,payload FROM ingestion_coverage').fetchone()
            self.assertEqual(coverage['state'],'bounded_complete',dict(coverage))
            self.assertEqual(json.loads(coverage['payload'])['chain']['pages'],CATALOG_YEARS*12+1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0],CATALOG_YEARS*12+1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_coverage_pages').fetchone()[0],CATALOG_YEARS*12+1)

    def test_failed_commit_preserves_month_and_restart_does_not_duplicate_records(self):
        from app.ingestion_listing import enumerate_listing
        from app.postgres import PostgresRepository
        import sqlite3
        with self.repo.connection() as db:
            db.execute('CREATE TABLE checkpoint_fault(enabled INTEGER)')
            db.execute('INSERT INTO checkpoint_fault VALUES (1)')
            if hasattr(db,'raw'):
                from psycopg.errors import CheckViolation
                error=CheckViolation
                db.execute("""CREATE FUNCTION fail_month_commit() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN IF (SELECT enabled FROM checkpoint_fault)=1 THEN RAISE EXCEPTION 'test crash'
                    USING ERRCODE='23514'; END IF; RETURN NEW; END; $$""")
                db.execute('CREATE TRIGGER fail_month_commit BEFORE INSERT ON source_runs FOR EACH ROW EXECUTE FUNCTION fail_month_commit()')
            else:
                error=sqlite3.IntegrityError
                db.execute("""CREATE TRIGGER fail_month_commit BEFORE INSERT ON source_runs
                    WHEN (SELECT enabled FROM checkpoint_fault)=1 BEGIN SELECT RAISE(ABORT,'test crash'); END""")
        job=self.claim()
        with patch('collectors.sources.fetch',side_effect=self.fetch),self.assertRaises(error):
            enumerate_listing(self.repo,job)
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT cursor FROM ingestion_listing_requests').fetchone()[0])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0],0)
            db.execute('UPDATE checkpoint_fault SET enabled=0')
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?',(job['id'],))
        self.repo=PostgresRepository(self.repo.database_url) if hasattr(self.repo,'database_url') else LocalRepository(str(self.repo.path))
        retried=self.claim()
        self.assertIsNotNone(retried)
        with patch('collectors.sources.fetch',side_effect=self.fetch):
            enumerate_listing(self.repo,retried)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0],1)
            cursor=json.loads(db.execute('SELECT cursor FROM ingestion_listing_requests').fetchone()[0])
            self.assertNotEqual(cursor['publication_month'][:7],self.requests[0])
        self.assertEqual(self.requests,[self.window['from_date'][:7]]*2)

    def test_expired_lease_cannot_commit_month_progress(self):
        from app.ingestion_listing import enumerate_listing
        from app.job_queue import LeaseLost
        job=self.claim()
        def expire(*args,**options):
            with self.repo.connection() as db:
                db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?',(job['id'],))
            return self.fetch(*args,**options)
        with patch('collectors.sources.fetch',side_effect=expire),self.assertRaises(LeaseLost):
            enumerate_listing(self.repo,job)
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT cursor FROM ingestion_listing_requests').fetchone()[0])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_coverage_pages').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0],0)

    def test_changed_source_owner_cannot_commit_month_progress(self):
        from app.ingestion_listing import enumerate_listing
        from app.ingestion_routes import RouteChanged,set_route
        job=self.claim()
        def revoke(*args,**options):
            set_route(self.repo,'source:'+self.source,'paused',1,{'reason':'test source revocation'})
            return self.fetch(*args,**options)
        with patch('collectors.sources.fetch',side_effect=revoke),self.assertRaises(RouteChanged):
            enumerate_listing(self.repo,job)
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT cursor FROM ingestion_listing_requests').fetchone()[0])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0],0)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class MonthlyQueuePostgresTest(MonthlyQueueTest):
    repository=contracts.IngestionPostgresTest.repository


class MonthlyCalendarProofTest(unittest.TestCase):
    def setUp(self):
        self.raw={'adapter':'html','label':'Calendar','url':'https://publisher.example.org/calendar',
            'allowed_hosts':['publisher.example.org'],'path_prefix':'/','jurisdiction':'federal','branch':'executive',
            'role':'gazette','geography':{'jurisdiction':'federal'},'config':{'date_partition':'month','listing_tag':'main',
                'request':{'query':{'year':'{publication_year}','month':'{publication_month_number}'}},
                'record_reader':{'record':{'tag':'td','class':'edition'},'link':{'tag':'a'},'fields':{'title':{'tag':'a'}},'kind':'publication',
                    'literal_link':{'attribute':'onclick','function':'Download','date_pattern':r'/(?P<year>[0-9]{4})-(?P<month>[0-9]{2})-(?P<day>[0-9]{2})'}},
                'month_calendar':{'day_selector':{'tag':'td'},'month_pattern':r'MONTH=(?P<month>[0-9]{1,2});','year_pattern':r'YEAR=(?P<year>[0-9]{4});'}}}
        self.source=validate_source(self.raw)
        self.cursor={'source':self.source['id'],'start_date':'2024-02-10','end_date':'2024-02-20','page':1}

    def body(self,count=29,extra='',period='MONTH=2;YEAR=2024;',unknown=False,empty=False):
        cells=[]
        for day in range(1,count+1):
            if day==15 and not empty:
                cells.append('<td class="edition"><a href="#" onclick="Download(\'/2024-02-15.pdf\')">15</a>'+extra+'</td>')
            elif day==16 and unknown:
                cells.append('<td><a href="#" onclick="Unknown()">16</a></td>')
            else:
                cells.append('<td>'+str(day)+'</td>')
        return ('<main><table>'+''.join(cells)+'</table></main><script>'+period+'</script>').encode()

    def run_calendar(self,body):
        from collectors.sources import _listing_page
        with patch('collectors.sources.fetch',return_value=body):
            return _listing_page(self.source,monthly_cursor(self.cursor))

    def test_complete_leap_calendar_proves_end_without_page_or_day_bruteforce(self):
        _,_,records,metadata=self.run_calendar(self.body())
        self.assertEqual(metadata['exhaustion'],'explicit_end')
        self.assertEqual(metadata['calendar_evidence'],{'month':'2024-02-01','days':29,'publication_cells':1})
        self.assertEqual(records[0]['published_at'],'2024-02-15')

    def test_empty_month_needs_complete_period_and_day_evidence(self):
        from collectors.protocols import parse_html
        records,metadata=parse_html(self.body(empty=True),self.source,self.source['url'])
        self.assertEqual(records,[])
        self.assertEqual(metadata['exhaustion'],'unknown')
        _,_,records,metadata=self.run_calendar(self.body(empty=True))
        self.assertEqual(records,[])
        self.assertEqual(metadata['exhaustion'],'explicit_end')
        self.assertEqual(metadata['calendar_evidence']['publication_cells'],0)
        for body in (self.body(count=28,empty=True),self.body(period='MONTH=3;YEAR=2024;',empty=True),
                     b'<html><title>403 Access denied</title><main></main></html>'):
            with self.subTest(body=body),self.assertRaises(ValueError):
                self.run_calendar(body)

    def test_truncated_duplicate_or_unrepresented_publication_cells_are_rejected(self):
        cases=[self.body(28),self.body(extra='<a href="#"></a>'),self.body(unknown=True),
               self.body().replace(b'<td>29</td>',b'<td>28</td>')]
        for body in cases:
            with self.subTest(body=body),self.assertRaises(ValueError):
                self.run_calendar(body)

    def test_missing_wrong_or_ambiguous_period_cannot_prove_a_month(self):
        for period in ('','MONTH=3;YEAR=2024;','MONTH=2;YEAR=2023;','MONTH=2;MONTH=2;YEAR=2024;'):
            with self.subTest(period=period),self.assertRaises(ValueError):
                self.run_calendar(self.body(period=period))
