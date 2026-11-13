"""Probe legacy public evidence without manufacturing newer resource registrations."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_ingestion_contracts as contracts
from app.extraction_jobs import register_documents
from app.ingestion_resources import record_version, register_resource
from app.ingestion_routes import set_route
from tools.validate_page_validation_upgrade import retained_document


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class RetainedPdfPostgresTest(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        environment=patch.dict(os.environ,{'DENTRO_DATA_DIR':str(self.root),'DENTRO_SOURCE_ARCHIVE':str(self.root/'archive'),
            'V12_ARCHIVE_ROOTS':'[]','V12_RETAINED_PDF_DIRS':'[]'})
        environment.start();self.addCleanup(environment.stop)
        self.repo=contracts.IngestionPostgresTest.repository(self,self.root/'unused')

    def document(self,body=b'%PDF-1.4\npublic fixture\n%%EOF\n',prefix='legacy_source'):
        digest=hashlib.sha256(body).hexdigest()
        return {'url':'https://publisher.example.org/'+digest+'.pdf','sha256':digest,
            'archive_key':prefix+'/'+digest,'media_type':'application/pdf'}

    def cache(self,document,page=1,policy=1,payload=None):
        content={'page':page,'text':'Retained native public text.'} if payload is None else payload
        with self.repo.connection() as db:
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (document['sha256'],page,'native',policy,json.dumps(content),'{}',0))
        return content

    def legacy(self,document):
        register_documents(self.repo,[{'url':'https://publisher.example.org/concurso',
            'title':'Official publication','documents':[document]}])

    def modern(self,document):
        with self.repo.connection() as db:
            active=db.execute("SELECT 1 FROM ingestion_routes WHERE id='shared-resources'").fetchone()
        if active is None:set_route(self.repo,'shared-resources','v2',0,{'reason':'isolated fixture'})
        key=register_resource(self.repo,'source',document['url'])
        record_version(self.repo,key,document)

    def archive(self,document,body=b'%PDF-1.4\npublic fixture\n%%EOF\n',root=None):
        path=(self.root/'archive' if root is None else root)/document['archive_key']
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(body)
        return path

    def diagnostic(self):
        return json.loads((self.root/'pdf-selection.json').read_text())

    def test_legacy_only_registry_selects_exact_public_bytes_without_seeding(self):
        document=self.document();self.legacy(document)
        cached=self.cache(document);path=self.archive(document)
        selected,page,actual,location=retained_document(self.repo,self.root)
        self.assertEqual((selected['sha256'],selected['url'],page,actual,location),
            (document['sha256'],document['url'],1,cached,str(path)))
        self.assertEqual(selected['publication_url'],'https://publisher.example.org/concurso')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT payload FROM document_page_versions').fetchone()[0],json.dumps(cached))
        self.assertTrue(self.diagnostic()['selected'])

    def test_newer_registry_remains_supported(self):
        document=self.document();self.modern(document);self.cache(document);self.archive(document)
        selected,*_=retained_document(self.repo,self.root)
        self.assertEqual(selected,document)

    def test_cache_and_matching_filename_do_not_establish_public_provenance(self):
        document=self.document();self.cache(document);self.archive(document)
        with self.assertRaisesRegex(ValueError,'"candidates": 0'):retained_document(self.repo,self.root)
        self.assertEqual(self.diagnostic()['bytes_unavailable'],0)

    def test_missing_or_corrupt_bytes_are_distinct_from_missing_metadata(self):
        document=self.document();self.legacy(document);self.cache(document)
        for body in (None,b'%PDF-1.4\nwrong content\n%%EOF\n'):
            if body is not None:self.archive(document,body)
            with self.subTest(body=body),self.assertRaisesRegex(ValueError,'"bytes_unavailable": 1'):
                retained_document(self.repo,self.root)
            self.assertEqual(self.diagnostic()['candidates'],1)

    def test_matching_hash_still_requires_pdf_format(self):
        body=b'not a PDF';document=self.document(body)
        self.legacy(document);self.cache(document);self.archive(document,body)
        with self.assertRaisesRegex(ValueError,'"invalid_pdf": 1'):retained_document(self.repo,self.root)

    def test_latest_native_policy_is_selected_deterministically(self):
        document=self.document();self.legacy(document);self.archive(document)
        self.cache(document,policy=1);expected=self.cache(document,policy=2,payload={'page':1,'text':'New cache.'})
        self.assertEqual(retained_document(self.repo,self.root)[2],expected)

    def test_malformed_metadata_does_not_become_file_identity(self):
        document=self.document();self.modern(document);self.cache(document);self.archive(document)
        values=[[],{'archive_key':'../private','sha256':document['sha256'],'media_type':'application/pdf'},
            {**document,'url':'file:///private/document.pdf'},{**document,'url':123},{**document,'sha256':'b'*64}]
        for value in values:
            with self.repo.connection() as db:db.execute('UPDATE resource_versions SET payload=?',(json.dumps(value),))
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'"invalid_metadata": 1'):
                retained_document(self.repo,self.root)

    def test_malformed_cached_pages_are_rejected(self):
        document=self.document();self.legacy(document);self.cache(document);self.archive(document)
        for payload in ('not-json','[]','{"page":true,"text":"bad"}','{"page":2,"text":"wrong page"}',
                        '{"page":1,"text":null}'):
            with self.repo.connection() as db:db.execute('UPDATE document_page_versions SET payload=?',(payload,))
            with self.subTest(payload=payload),self.assertRaisesRegex(ValueError,'"invalid_metadata": 1'):
                retained_document(self.repo,self.root)

    def test_external_archive_copy_restores_only_exact_digest_bytes(self):
        document=self.document();self.legacy(document);self.cache(document)
        source=self.archive(document,root=self.root/'retained')
        with patch.dict(os.environ,{'V12_ARCHIVE_ROOTS':json.dumps([str(self.root/'retained')])}):
            selected,_,_,location=retained_document(self.repo,self.root)
        self.assertEqual(Path(location).read_bytes(),source.read_bytes())
        self.assertEqual(selected['sha256'],document['sha256'])

    def test_retained_pdf_filename_is_not_used_as_identity(self):
        document=self.document();self.legacy(document);self.cache(document)
        retained=self.root/'retained';retained.mkdir()
        (retained/'unrelated-name.pdf').write_bytes(b'%PDF-1.4\npublic fixture\n%%EOF\n')
        with patch.dict(os.environ,{'V12_RETAINED_PDF_DIRS':json.dumps([str(retained)])}):
            self.assertEqual(retained_document(self.repo,self.root)[0]['sha256'],document['sha256'])

    def test_legacy_search_is_not_starved_by_sixteen_missing_modern_pdfs(self):
        for number in range(16):
            document=self.document(b'%PDF-1.4\n'+str(number).encode()+b'\n%%EOF\n')
            self.modern(document);self.cache(document)
        legacy=self.document();self.legacy(legacy);self.cache(legacy);self.archive(legacy)
        self.assertEqual(retained_document(self.repo,self.root)[0]['sha256'],legacy['sha256'])
        self.assertEqual(self.diagnostic()['candidates'],17)

    def test_legacy_probe_stops_at_sixteen_distinct_digests(self):
        fixtures=[]
        for number in range(17):
            body=b'%PDF-1.4\n'+str(number).encode()+b'\n%%EOF\n'
            fixtures.append((self.document(body),body))
        fixtures.sort(key=lambda fixture:fixture[0]['sha256'])
        for document,_ in fixtures:self.legacy(document);self.cache(document)
        self.archive(*fixtures[-1])
        with self.assertRaisesRegex(ValueError,'"candidates": 16'):retained_document(self.repo,self.root)

    def test_legacy_selection_reaches_real_worker_and_reversible_decisions(self):
        import io
        import psycopg
        from psycopg.conninfo import conninfo_to_dict,make_conninfo
        from pypdf import PdfWriter
        from app.postgres import PostgresRepository
        from tools.validate_page_validation_upgrade import provision_runtime_logins,validation_rehearsal
        stream=io.BytesIO();writer=PdfWriter();writer.add_blank_page(width=595,height=842);writer.write(stream)
        body=stream.getvalue();document=self.document(body)
        self.legacy(document);cached=self.cache(document,payload={'page':1,'text':'Wrong legacy extraction.',
            'validation':{'accepted':True}})
        self.archive(document,body)
        names={'host':'PGHOST','port':'PGPORT','dbname':'PGDATABASE','user':'PGUSER','password':'PGPASSWORD','options':'PGOPTIONS'}
        environment=patch.dict(os.environ,{names[key]:value for key,value in conninfo_to_dict(self.repo.database_url).items() if key in names})
        environment.start();self.addCleanup(environment.stop)
        logins=provision_runtime_logins()
        # The watchdog must carry this test's schema in its explicit connection locator.
        logins={key:make_conninfo(self.repo.database_url,**conninfo_to_dict(value)) for key,value in logins.items()}
        application=object.__new__(PostgresRepository);application.database_url=logins['application']
        result=validation_rehearsal(application,logins['validator'],self.root)
        outcomes=result['worker_outcomes']
        self.assertNotEqual(outcomes[0]['outcome'],'accepted')
        self.assertEqual([item['outcome'] for item in outcomes[1:]],['accepted','unresolved','accepted'])
        self.assertGreater(outcomes[-1]['generation'],outcomes[1]['generation'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT payload FROM document_page_versions').fetchone()[0],json.dumps(cached))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_validation_outbox').fetchone()[0],4)
        with psycopg.connect(logins['application']) as db:
            self.assertFalse(db.execute("SELECT has_table_privilege(current_user,'page_validation_decisions','INSERT')").fetchone()[0])
