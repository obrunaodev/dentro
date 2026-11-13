"""Exact reference pages remain bounded and stable across restarts and new ingestion."""
import os
import unittest
from app.document_reference_backfill import backfill_references
from app.document_reassessment_refs import QUERY,reference_page
import test_document_reference_backfill as history


class ReferencePageTest(unittest.TestCase):
    setUp=history.ReferenceBackfillTest.setUp
    seed=history.ReferenceBackfillTest.seed
    document=history.ReferenceBackfillTest.document

    def test_exact_pages_exclude_unrelated_rows_and_ignore_later_arrivals(self):
        self.seed([(i,1,{'documents':[self.document('b'*64 if i<=1000 else 'a'*64)]}) for i in range(1,1222)])
        for _ in range(13):backfill_references(self.repo,'fixture')
        page=reference_page(self.repo,'a'*64)
        self.assertEqual(len(page['references']),100)
        with self.repo.connection() as db:
            import json
            db.execute('INSERT INTO source_observations(rowid,run_id,payload) VALUES (1222,1,?)',
                (json.dumps({'documents':[self.document()]}),))
        second=reference_page(self.repo,'a'*64,page['cursor'])
        final=reference_page(self.repo,'a'*64,second['cursor'])
        self.assertEqual([len(p['references']) for p in (page,second,final)],[100,100,21])
        self.assertTrue(final['exhausted'])
        self.assertEqual({r['observation_id'] for p in (page,second,final) for r in p['references']},set(range(1001,1222)))

    def test_multiple_urls_per_observation_and_nonpositive_ids(self):
        self.seed([(-1,1,{'documents':[self.document(),self.document(url='https://publisher.example.org/other.pdf')]}),
                   (0,2,{'documents':[self.document()]})])
        backfill_references(self.repo,'fixture')
        cursor=None;seen=[]
        for _ in range(4):
            page=reference_page(self.repo,'a'*64,cursor,1)
            seen.extend(page['references']);cursor=page['cursor']
            if page['exhausted']:break
        self.assertEqual(len(seen),3)
        self.assertEqual(len({(r['observation_id'],r['document_url']) for r in seen}),3)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class ReferencePagePostgresTest(ReferencePageTest):
    setUp=history.ReferenceBackfillPostgresTest.setUp

    def test_explain_uses_exact_reference_index(self):
        self.seed([(i,1,{'documents':[self.document('b'*64 if i<=1000 else 'a'*64)]}) for i in range(1,1222)])
        for _ in range(13):backfill_references(self.repo,'fixture')
        with self.repo.connection() as db:
            db.execute('ANALYZE source_document_references')
            plan='\n'.join(row[0] for row in db.execute('EXPLAIN (ANALYZE, BUFFERS) '+QUERY,('a'*64,0,'','a'*64,1221,100)))
        self.assertIn('Index',plan)
        self.assertRegex(plan,r'Index Cond:.*digest')
        print(plan)
