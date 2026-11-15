"""Verify mixed-format repository results and metadata-first reads on isolated PostgreSQL."""
from contextlib import contextmanager
import json
import os
import tracemalloc
import unittest
import uuid

import psycopg
from psycopg import sql

from app import postgres
from app.observation_content import StorageCodecError
from app.observation_semantics import CANONICAL_POLICY
from app.observation_storage import prepare_storage,store_observation
from app.review_pages import observation_page
from app.search_coverage import search_coverage


class TracedRepository(postgres.PostgresRepository):
    def __init__(self,url):
        self.calls=[]
        self.candidate_columns=[]
        self.on_candidates=None
        super().__init__(url)

    @contextmanager
    def connection(self):
        calls=self.calls
        columns=self.candidate_columns
        owner=self
        class Trace(postgres.Connection):
            def execute(self,query,params=()):
                calls.append((query,params))
                result=super().execute(query,params)
                if query.startswith('WITH candidates'):
                    columns.append([column.name for column in result.description])
                    if owner.on_candidates is not None:
                        operation=owner.on_candidates;owner.on_candidates=None
                        operation()
                return result
        with psycopg.connect(self.database_url,row_factory=postgres.row_factory) as raw:
            yield Trace(raw)


class ObservationReadsTest(unittest.TestCase):
    def setUp(self):
        base=os.environ.get('DENTRO_TEST_DATABASE_URL')
        if not base:raise RuntimeError('DENTRO_TEST_DATABASE_URL must identify an isolated PostgreSQL test database')
        self.schema='st05_'+uuid.uuid4().hex
        with psycopg.connect(base) as db:
            db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.repo=TracedRepository(psycopg.conninfo.make_conninfo(base,options='-csearch_path='+self.schema))
        from app.observation_content import storage_policy
        policy,descriptor=storage_policy()
        with self.repo.connection() as db:
            db.execute('INSERT INTO observation_storage_policies(policy_id,descriptor) VALUES(?,?)',
                (policy,json.dumps(descriptor,sort_keys=True,ensure_ascii=True,separators=(',',':'))))
            db.execute("UPDATE observation_storage_control SET mode='mixed',revision=1,write_policy_id=?",(policy,))

    def payload(self,label='same',text=None):
        return {'url':'https://official.invalid/notice','title':label,'documents':[
            {'url':'https://official.invalid/file.pdf','sha256':'a'*64,'archive_key':'original/'+'a'*64,
             'status':'extracted','pages':[{'page':1,'text':'x'*5000 if text is None else text}]}]}

    def add(self,payload=None,normalized=False,source='official',raw=None,run=None):
        body=self.payload() if payload is None else payload
        text=json.dumps(body,ensure_ascii=False) if raw is None else raw
        prepared=prepare_storage(text) if normalized else None
        with self.repo.connection() as db:
            db.execute('BEGIN')
            if run is None:
                run=db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES(?,?,?,?)',
                    (source,'partial','2026-11-15T00:00:00Z',json.dumps({'source':source,'checked_at':'2026-11-15T00:00:00Z'}))).lastrowid
            if normalized:observed=store_observation(db,prepared,run).observation_id
            else:observed=db.execute('INSERT INTO source_observations(run_id,payload) VALUES(?,?) RETURNING id',(run,text)).fetchone()[0]
        return observed,run

    def legacy_expected(self,run=None):
        with self.repo.connection() as db:
            rows=db.execute('''SELECT o.id,o.run_id,o.payload,r.source_id FROM source_observations o JOIN source_runs r
                ON r.id=o.run_id ORDER BY o.id DESC LIMIT 5000''').fetchall()
        seen,result=set(),[]
        for row in rows:
            if run is not None and row['run_id']!=run:continue
            payload=json.loads(row['payload'])
            key=(row['source_id'],json.dumps(payload,sort_keys=True,ensure_ascii=False))
            if run is None and key in seen:continue
            seen.add(key);result.append({'id':row['id'],'run_id':row['run_id'],**payload})
            if len(result)==500:break
        return result

    def code(self,expected,call):
        with self.assertRaises(StorageCodecError) as caught:call()
        self.assertEqual(caught.exception.code,expected)

    def clone(self,observed,run,count,indexed):
        with self.repo.connection() as db:
            db.execute('''INSERT INTO source_observations(run_id,payload,payload_storage_version,payload_storage_policy_id,
                original_payload_sha256,payload_projection_sha256,payload_snapshot_id)
                SELECT o.run_id,o.payload,o.payload_storage_version,o.payload_storage_policy_id,
                o.original_payload_sha256,o.payload_projection_sha256,o.payload_snapshot_id
                FROM source_observations o CROSS JOIN generate_series(1,?) copies WHERE o.id=?''',(count,observed))
            if indexed:
                db.execute('''INSERT INTO observation_listing_keys SELECT o.id,o.payload_storage_generation,k.canonical_policy,
                    k.original_sha256,k.original_bytes,k.semantic_sha256 FROM source_observations o
                    JOIN observation_listing_keys k ON k.observation_id=?
                    WHERE o.run_id=? ON CONFLICT DO NOTHING''',(observed,run))

    def test_mixed_getters_match_original_dtos_missing_ids_and_source_scopes(self):
        p=self.payload();old,old_run=self.add(p)
        ref,ref_run=self.add(p,True,source='other')
        self.assertEqual(self.repo.observation(old),{'id':old,'run_id':old_run,**p})
        self.assertEqual(self.repo.observation(ref),{'id':ref,'run_id':ref_run,**p})
        self.assertIsNone(self.repo.observation(999999))
        self.assertIsNone(self.repo.observation(None))
        self.assertEqual(self.repo.source_observations(),[{'id':ref,'run_id':ref_run,**p},{'id':old,'run_id':old_run,**p}])

    def test_legacy_key_order_escaping_and_whitespace_keep_old_semantic_dedup(self):
        p=self.payload();p['label']='é'
        self.add(raw=json.dumps(p,ensure_ascii=True,sort_keys=True,indent=2))
        latest,run=self.add(raw=json.dumps(p,ensure_ascii=False,separators=(',',':')))
        self.assertEqual(self.repo.source_observations(),self.legacy_expected())
        self.assertEqual(self.repo.source_observations(),[{'id':latest,'run_id':run,**p}])

    def test_indexed_equivalent_but_byte_different_records_deduplicate(self):
        p=self.payload();p['label']='é'
        self.add(p,True,raw=json.dumps(p,ensure_ascii=True,sort_keys=True,indent=2))
        newest,run=self.add(p,True,raw=json.dumps(p,ensure_ascii=False,separators=(',',':')))
        self.assertEqual(self.repo.source_observations(),[{'id':newest,'run_id':run,**p}])

    def test_python_numeric_distinctions_are_not_replaced_by_jsonb_equality(self):
        for value in (1,1.0,-0.0,0.0):
            p=self.payload(str(type(value))+str(value));p['title']='same';p['value']=value
            self.add(p,True)
        self.assertEqual(len(self.repo.source_observations()),4)

    def test_run_filter_keeps_duplicates_and_original_order(self):
        p=self.payload();one,run=self.add(p,True)
        two,_=self.add(p,True,run=run)
        self.assertEqual([p['id'] for p in self.repo.source_observations(run)],[two,one])
        self.assertEqual(len(self.repo.source_observations()),1)

    def test_5000_candidate_boundary_and_thousands_of_indexed_duplicates_are_metadata_only(self):
        self.add(self.payload('outside-window'),True)
        seed,run=self.add(normalized=True)
        self.clone(seed,run,5100,True)
        self.repo.calls.clear()
        result=self.repo.source_observations()
        self.assertEqual(len(result),1)
        body_queries=[q for q,p in self.repo.calls if 'FROM observation_text_blobs' in q]
        self.assertEqual(len(body_queries),1)
        self.assertLessEqual(len(self.repo.calls),50)
        self.assertTrue(self.repo.candidate_columns)
        self.assertTrue(all('payload' not in columns for columns in self.repo.candidate_columns))

    def test_unindexed_exact_legacy_duplicates_are_not_all_sent_to_python(self):
        seed,run=self.add()
        self.clone(seed,run,1100,False)
        self.repo.calls.clear()
        result=self.repo.source_observations()
        self.assertEqual(len(result),1)
        self.assertLessEqual(len(self.repo.calls),16)
        self.assertEqual(sum('AS physical_payload' in q for q,p in self.repo.calls),1)

    def test_500_results_keep_order_and_have_bounded_memory(self):
        with self.repo.connection() as db:
            run=db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES(?,?,?,?)',
                           ('official','partial','2026-11-15','{}')).lastrowid
            db.execute('''INSERT INTO source_observations(run_id,payload) SELECT ?,
                json_build_object('url','https://official.invalid/'||i,'title',i::text)::text FROM generate_series(1,510) i''',(run,))
        self.repo.calls.clear();tracemalloc.start()
        result=self.repo.source_observations()
        _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
        self.assertEqual(len(result),500)
        self.assertEqual([p['title'] for p in result],[str(i) for i in range(510,10,-1)])
        self.assertLess(peak,32*1024*1024)
        self.assertLessEqual(len(self.repo.calls),2100)

    def test_review_projection_preserves_top_level_and_document_text_without_page_fetches(self):
        p=self.payload();p['act_text']='A'*5000;p['documents'][0]['text']='D'*5000
        observed,run=self.add(p,True)
        self.repo.calls.clear()
        result=observation_page(self.repo,limit=1)
        expected={**p,'documents':[{k:v for k,v in p['documents'][0].items() if k!='pages'}|{'extracted_pages':1}]}
        self.assertEqual(result,{'items':[{'id':observed,'run_id':run,**expected}],'next_cursor':None})
        prepared=prepare_storage(json.dumps(p,ensure_ascii=False))
        selected={s.blob_sha256 for s in prepared.content.slots if '/pages/' not in s.json_pointer}
        fetched={value for q,params in self.repo.calls if 'FROM observation_text_blobs' in q
                 for value in params if isinstance(value,str) and len(value)==64}
        self.assertEqual(fetched,selected)

    def test_review_cursor_remains_stable_after_new_run_and_mixed_formats(self):
        ids=[]
        for i in range(5):ids.append(self.add(self.payload(str(i)),bool(i%2))[0])
        first=observation_page(self.repo,limit=2)
        self.add(self.payload('new'),True)
        second=observation_page(self.repo,before_id=first['next_cursor'],limit=2)
        third=observation_page(self.repo,before_id=second['next_cursor'],limit=2)
        self.assertEqual([r['id'] for page in (first,second,third) for r in page['items']],list(reversed(ids)))

    def test_corrupt_returned_content_is_not_exposed_as_a_projection(self):
        observed,_=self.add(normalized=True)
        with self.repo.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute("UPDATE observation_text_blobs SET literal=replace(literal,'x','y')")
        self.code('storage_integrity_error',lambda:self.repo.observation(observed))
        self.code('storage_integrity_error',lambda:self.repo.source_observations())

    def test_review_verifies_returned_act_text_but_does_not_claim_omitted_page_integrity(self):
        p=self.payload();p['act_text']='A'*5000
        observed,_=self.add(p,True)
        prepared=prepare_storage(json.dumps(p,ensure_ascii=False))
        act=next(s.blob_sha256 for s in prepared.content.slots if s.json_pointer=='/act_text')
        with self.repo.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute("UPDATE observation_text_blobs SET literal=replace(literal,'A','B') WHERE blob_sha256=?",(act,))
        self.code('storage_integrity_error',lambda:observation_page(self.repo,limit=1))

    def test_stale_generation_keys_are_not_reused_after_a_legacy_update(self):
        one,_=self.add(normalized=True)
        p=self.payload('new')
        with self.repo.connection() as db:
            db.execute('UPDATE source_observations SET payload_storage_version=1,payload_snapshot_id=NULL,payload=? WHERE id=?',
                       (json.dumps(p),one))
        two,run=self.add(p,True)
        self.assertEqual(self.repo.source_observations(),[{'id':two,'run_id':run,**p}])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM observation_listing_keys WHERE observation_id=?',(one,)).fetchone()[0],1)

    def test_metadata_coverage_indexes_and_run_summaries_match_before_and_after_conversion(self):
        p=self.payload();p.update(contest_key='generic-key',assessment={'fields':{'role_status':'confirmed_it'},'missing':[],'category':'confirmed'},
                                  diary_origin={'act_url':p['url']+'#act','act_isolated':True})
        observed,run=self.add(p)
        before=self.repo.collection_coverage()
        summaries=(self.repo.source_runs(),self.repo.source_run(run),self.repo.source_status(),self.repo.source_changes(),self.repo.history_sweeps())
        from app.observation_storage import load_observation
        with self.repo.connection() as db:
            token=load_observation(db,observed,'official').token
        with self.repo.connection() as db:
            db.execute('BEGIN')
            store_observation(db,prepare_storage(json.dumps(p,ensure_ascii=False)),run,token)
        self.assertEqual(self.repo.collection_coverage(),before)
        self.assertEqual((self.repo.source_runs(),self.repo.source_run(run),self.repo.source_status(),self.repo.source_changes(),self.repo.history_sweeps()),summaries)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT payload::jsonb->>'url' FROM source_observations WHERE id=?",(observed,)).fetchone()[0],p['url'])
            db.execute('INSERT INTO collection_manifests VALUES(?,?,?)',(run,'official',json.dumps({'window':{},'listing_complete':True,'collection_complete':False})))
        self.assertEqual(search_coverage(self.repo,[{'id':'official'}])['listing_complete'],1)

    def test_getters_do_not_write_or_backfill_keys(self):
        observed,_=self.add()
        self.repo.calls.clear()
        self.repo.observation(observed);self.repo.source_observations();observation_page(self.repo)
        self.assertFalse(any(q.lstrip().upper().startswith(('INSERT','UPDATE','DELETE')) for q,p in self.repo.calls))
        with self.repo.connection() as db:self.assertEqual(db.execute('SELECT count(*) FROM observation_listing_keys').fetchone()[0],0)

    def test_schema_upgrade_keeps_old_rows_user_references_and_immutable_keys(self):
        observed,run=self.add(normalized=True)
        with self.repo.connection() as db:
            db.execute("INSERT INTO users(id,username,password_hash) VALUES(1,'fixture','not-a-password')")
            db.execute("INSERT INTO opportunities VALUES('saved','{}','confirmed')")
            db.execute("INSERT INTO saved VALUES(1,'saved')")
        postgres.PostgresRepository(self.repo.database_url)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT user_id,opportunity_id FROM saved').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT id,run_id FROM source_observations WHERE id=?',(observed,)).fetchone()[1],run)
            self.assertEqual(db.execute('SELECT max(version) FROM ingestion_schema_versions').fetchone()[0],62)
        with self.assertRaises(psycopg.Error),self.repo.connection() as db:
            db.execute("UPDATE observation_listing_keys SET semantic_sha256=repeat('b',64)")

    def test_source_json_cannot_override_event_ids_or_review_cursor(self):
        p=self.payload();p.update(id=900000,run_id=900000)
        observed,run=self.add(p,True)
        older,_=self.add(self.payload('second'))
        self.assertEqual(self.repo.observation(observed)['id'],observed)
        self.assertEqual(self.repo.observation(observed)['run_id'],run)
        listed=self.repo.source_observations()
        self.assertEqual([r['id'] for r in listed],[older,observed])
        first=observation_page(self.repo,limit=1)
        second=observation_page(self.repo,before_id=first['next_cursor'],limit=1)
        self.assertEqual(second['items'][0]['id'],observed)

    def test_metadata_selection_and_hydration_share_one_repeatable_read_snapshot(self):
        p=self.payload('before');observed,run=self.add(p)
        changed={**p,'title':'after'}
        def concurrent_write():
            with psycopg.connect(self.repo.database_url) as db:
                db.execute('UPDATE source_observations SET payload=%s WHERE id=%s',(json.dumps(changed),observed))
        self.repo.on_candidates=concurrent_write
        self.assertEqual(self.repo.source_observations(),[{'id':observed,'run_id':run,**p}])
        self.assertEqual(self.repo.source_observations(),[{'id':observed,'run_id':run,**changed}])

    def test_review_metadata_does_not_claim_integrity_of_omitted_page_bodies(self):
        observed,_=self.add(normalized=True)
        with self.repo.connection() as db:
            db.execute('SET LOCAL session_replication_role=replica')
            db.execute("UPDATE observation_text_blobs SET literal=replace(literal,'x','y')")
        self.repo.calls.clear()
        item=observation_page(self.repo,limit=1)['items'][0]
        self.assertEqual(item['id'],observed)
        self.assertNotIn('pages',item['documents'][0])
        self.assertEqual(item['documents'][0]['extracted_pages'],1)
        self.assertFalse(any('FROM observation_text_blobs' in q for q,p in self.repo.calls))
        self.code('storage_integrity_error',lambda:self.repo.observation(observed))

    def test_explicit_key_warmup_does_not_rewrite_unchanged_inline_observations(self):
        from app.observation_storage import load_observation
        p=self.payload();observed,run=self.add(p)
        with self.repo.connection() as db:
            db.execute("UPDATE observation_storage_control SET mode='inline_only'")
            token=load_observation(db,observed,'official').token
            before=dict(db.execute('SELECT id,run_id,payload,xmin,payload_storage_generation FROM source_observations WHERE id=?',(observed,)).fetchone())
        prepared=prepare_storage(json.dumps(p,ensure_ascii=False))
        with self.repo.connection() as db:
            db.execute('BEGIN')
            store_observation(db,prepared,run,token)
        with self.repo.connection() as db:
            after=dict(db.execute('SELECT id,run_id,payload,xmin,payload_storage_generation FROM source_observations WHERE id=?',(observed,)).fetchone())
            self.assertEqual(after,before)
            self.assertEqual(db.execute('SELECT count(*) FROM observation_listing_keys').fetchone()[0],1)

    def test_long_url_focus_and_archive_metadata_keep_existing_index_results(self):
        p=self.payload();p['url']+='?tracking='+'x'*1000;p['focus_opportunity_id']='generic-focus'
        p['documents'][0]['url']+='?origin='+'y'*1000
        observed,run=self.add(p,True)
        self.assertEqual(self.repo.observation(observed),{'id':observed,'run_id':run,**p})
        with self.repo.connection() as db:
            db.execute('SET LOCAL enable_seqscan=off')
            self.assertEqual(db.execute("SELECT id FROM source_observations WHERE payload::jsonb->>'url'=?",(p['url'],)).fetchone()[0],observed)
            self.assertEqual(db.execute("SELECT id FROM source_observations WHERE payload::jsonb->>'focus_opportunity_id'=?",('generic-focus',)).fetchone()[0],observed)
            plan=db.execute("EXPLAIN (FORMAT JSON) SELECT id FROM source_observations WHERE payload::jsonb->>'url'=?",(p['url'],)).fetchone()[0]
            self.assertIn('source_observation_url',json.dumps(plan))

    def test_nonempty_history_retries_and_document_changes_remain_summary_only(self):
        with self.repo.connection() as db:
            for marker in ('earlier','latest'):
                run=db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES(?,?,?,?)',
                    ('history','partial','2026-11-15',json.dumps({'focus_opportunity_id':'focus','marker':marker,
                      'document_retry_urls':['https://official.invalid/retry.pdf']}))).lastrowid
            db.execute('INSERT INTO source_document_retries VALUES(?,?,?,?,?,?,?)',
                ('history','https://official.invalid/retry.pdf',1,'2026-11-16','2026-11-15','test failure',run))
            db.execute('INSERT INTO source_document_changes(source_id,run_id,url,change,sha256) VALUES(?,?,?,?,?)',
                ('history',run,'https://official.invalid/retry.pdf','new','a'*64))
        sweeps=self.repo.history_sweeps()
        self.assertEqual(len(sweeps),1)
        self.assertEqual(sweeps[0]['marker'],'latest')
        self.assertEqual(sweeps[0]['document_retries'][0]['url'],'https://official.invalid/retry.pdf')
        self.assertEqual(self.repo.source_changes()[0]['run_id'],run)
        self.assertEqual(self.repo.source_run(run)['marker'],'latest')
        self.assertEqual(self.repo.source_status()[0]['last_attempt']['marker'],'latest')


if __name__=='__main__':unittest.main()
