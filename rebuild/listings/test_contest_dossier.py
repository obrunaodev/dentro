"""Verify dossier byte identity, provenance and visible extraction gaps."""
from datetime import date
from unittest import TestCase

from rebuild.institutions.source import canonical, digest
from rebuild.listings.contest_dossier import collect


class DossierTests(TestCase):
    def test_identical_bytes_preserve_both_origins_and_extract_once(self):
        raw = b'original bytes'
        checksum = digest(raw)
        urls = ['https://banca.example.org/edital.pdf','https://orgao.example.org/edital.pdf']
        calls = []

        class Storage:
            def ensure(self, body):
                calls.append(body)
                return {'content_digest':digest(body)}

        def crawler(notice, policy, window):
            return ({'notice':notice,'status':'complete_supported_graph','gaps':[],
                     'documents':[{'attachments':[{'sha256':checksum,'url':url}]} for url in urls]},
                    {url:{'raw':raw} for url in urls})

        def extract(body, deadline):
            calls.append('extract')
            return ['Primeira página','']

        report, documents, origins = collect({}, {}, date.today(), Storage(), crawler=crawler, extract=extract)
        self.assertNotIn('notice',report)
        self.assertEqual(documents[checksum],(len(raw),['Primeira página','']))
        self.assertEqual(origins,{(url,checksum) for url in urls})
        self.assertEqual(calls,[raw,'extract'])

    def test_retry_persists_each_page_and_alias_once(self):
        from uuid import uuid4

        from psycopg.types.json import Jsonb

        from rebuild.listings.contest_dossier import claim, enqueue, finish
        from rebuild.listings.runner import connect

        day = date.today()
        run, candidate, contest = digest(uuid4().bytes), digest(uuid4().bytes), uuid4()
        manifest = {'capture':{'fixture':True}}
        checksum = digest(b'one original')
        url = 'https://banca.example.org/edital.pdf'
        with connect() as db, db.transaction(force_rollback=True):
            payload = {'state':'checked'}
            receipt = digest(canonical(payload))
            db.execute('''INSERT INTO public.dentro_iaia_date_range_checkpoint
                (run_id,root_id,publication_day,attempt,input_digest,receipt_digest,payload)
                VALUES (%s,'dossier-fixture',%s,1,%s,%s,%s)''',
                (run,day,digest(b'inputs'),receipt,Jsonb(payload)))
            db.execute('''INSERT INTO public.dentro_iaia_daily_edition_intake
                (candidate_id,source_kind,publication_day,run_id,root_id,checkpoint_attempt,receipt_digest,
                 candidate,state,manifest,approval)
                VALUES (%s,'dou',%s,%s,'dossier-fixture',1,%s,%s,'queued',%s,%s)''',
                (candidate,day,run,receipt,Jsonb({}),Jsonb(manifest),Jsonb({})))
            enqueue(db,candidate,contest,manifest)
            enqueue(db,candidate,contest,manifest)
            job = claim(db)
            self.assertEqual(job[0],candidate)
            report = {'status':'complete_supported_graph'}
            self.assertEqual(finish(db,job,report,{checksum:(12,['Texto',''])},{(url,checksum)}),'pending')
            self.assertEqual(finish(db,job,report,{checksum:(12,['Texto','Nova'])},{(url,checksum)}),'held')
            db.execute('UPDATE public.dentro_iaia_contest_dossier SET next_attempt=clock_timestamp() WHERE candidate_id=%s',
                       (candidate,))
            job = claim(db)
            self.assertEqual(finish(db,job,report,{checksum:(12,['Texto','Nova'])},{(url,checksum)}),'complete')
            self.assertEqual(db.execute('''SELECT page,text_content FROM public.dentro_iaia_dossier_page
                WHERE content_digest=%s ORDER BY page''',(checksum,)).fetchall(),[(1,'Texto'),(2,'Nova')])
            self.assertEqual(db.execute('SELECT count(*) FROM public.dentro_iaia_dossier_origin WHERE candidate_id=%s',
                                        (candidate,)).fetchone(),(1,))

    def test_reader_reaches_banca_from_notice_without_event_input(self):
        from functools import partial

        from rebuild.blind.handoff import discover
        from rebuild.blind.test_handoff import EVENT, NOTICE, POLICY, ROOT, receipt

        banca = 'https://banca.org.br/events/view'
        pdf = 'https://files.org.br/public/blob'
        pages = {ROOT:'<a href="edicao">Concurso Público 007/2026</a>',
                 EVENT:f'<div class="document">10/11/2026 <a href="{banca}">Clique aqui</a></div>',
                 banca:f'<a href="{pdf}">Download</a>'}

        def fetcher(url, allowed, deadline, *, max_bytes):
            if url == pdf:
                return receipt(url,b'%PDF-1.4 fixture','application/pdf')
            return receipt(url,pages[url])

        class Storage:
            def ensure(self, body):
                return {'content_digest':digest(body)}

        report, _, origins = collect(NOTICE,POLICY,date(2026,11,9),Storage(),
                                     crawler=partial(discover,fetcher=fetcher),
                                     extract=lambda body,deadline: ['Remuneração inicial conforme tabela'])
        self.assertEqual({url for url,_ in origins},{pdf})
        self.assertEqual(report['excerpts']['remuneração'][0]['page'],1)
