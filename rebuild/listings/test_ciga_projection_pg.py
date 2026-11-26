"""Check the real immutable range and intake keys when a CIGA bulk run repeats."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
import os
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical, digest
from rebuild.listings.ciga_window_projection import project_capture
from rebuild.listings.range_http import retain
from rebuild.listings.source_ciga import entity_root, search_url
from rebuild.listings.test_ciga_open_data import ACT, DAY, fixture
from rebuild.listings.test_ciga_window import listing


@skipUnless(os.getenv('DENTRO_TEST_ARCHIVE_CATCHUP_DSN'),'Isolated PostgreSQL required')
class BulkProjection(TestCase):
    def test_bulk_replay_after_missing_original_leaves_one_positive_intake(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup);bodies=Path(tmp.name)
        db=psycopg.connect(os.environ['DENTRO_TEST_ARCHIVE_CATCHUP_DSN'],autocommit=True);self.addCleanup(db.close)
        root_id='test-'+uuid4().hex;key=digest(canonical(['range',root_id]));scope='municipal:legislative:42:4299001'
        label='Câmara de Exemplo';root=entity_root('99');url='https://diariomunicipal.sc.gov.br/atos/6789'
        target=dict(root=dict(id=root_id,scope=scope,kind='publication_directory',branch='legislative'),
                    url=root,profile=dict(adapter='portal',protocol='ciga-entity-daily',entity_label=label))
        def cleanup():
            for table in ('official_act_intake','date_range_checkpoint'):
                db.execute(f'DELETE FROM public.dentro_iaia_{table} WHERE root_id=%s',(root_id,))
            for table in ('archive_catchup','archive_window','source_recheck_schedule'):
                db.execute(f'DELETE FROM public.dentro_iaia_{table} WHERE schedule_key=%s',(key,))
            db.execute('DELETE FROM public.dentro_iaia_official_source_history WHERE route_key=%s',(root_id,))
        self.addCleanup(cleanup)
        db.execute("""INSERT INTO public.dentro_iaia_source_recheck_schedule
            (schedule_key,kind,target,first_day,due_day,available_at) VALUES (%s,'range',%s,%s,%s,now())""",
                   (key,Jsonb(target),DAY,DAY))
        db.execute("""INSERT INTO public.dentro_iaia_official_source_history
            (scope,kind,route_key,evidence_sha256,observed_on,url,evidence) VALUES (%s,'diario',%s,%s,%s,%s,'{}')""",
                   (scope,root_id,key,DAY,root))
        listing_sha=retain(bodies,listing(label,DAY,DAY,1,[(6789,DAY,label)]))
        manifest=dict(protocol='ciga_complete_window_v1',root=root,issuer=label,start=str(DAY),end=str(DAY),
                      acts={url:str(DAY)},total=1,pages=[dict(url=search_url(root,DAY,DAY),sha256=listing_sha)])
        sha=retain(bodies,canonical(manifest))
        db.execute("""INSERT INTO public.dentro_iaia_archive_window
           (schedule_key,revision,first_day,last_day,attempt,state,evidence_sha256)
           SELECT schedule_key,encode(sha256(convert_to(jsonb_build_array(target->'root',target->'url',
             target->'profile')::text,'UTF8')),'hex'),%s,%s,1,'complete',%s
           FROM public.dentro_iaia_source_recheck_schedule WHERE schedule_key=%s""",(DAY,DAY,sha,key))
        raw,res,package=fixture({'autopublicacoes':[dict(ACT,titulo='Aviso',texto='<body>Concurso público.</body>')]})
        retain(bodies,raw);package['name']='fixture';package_sha=retain(bodies,canonical(dict(success=True,result=package)))
        capture=dict(first=str(DAY),last=str(DAY),package_url='https://dados.ciga.sc.gov.br/api/3/action/package_show?id=fixture',
                     package_sha256=package_sha,resources=[])
        self.assertEqual(project_capture(db,bodies,capture)['partial_dates'],1)
        self.assertEqual(0,db.execute('SELECT count(*) FROM public.dentro_iaia_archive_catchup WHERE schedule_key=%s',(key,)).fetchone()[0])
        capture['resources']=[dict(res,package_sha256=package_sha)]
        first=project_capture(db,bodies,capture)
        self.assertEqual((1,1,1),(first['processed_acts'],first['checked_dates'],first['publication_leads']))
        self.assertEqual(first,project_capture(db,bodies,capture))
        for table in ('official_act_intake','archive_catchup'):
            field,value=('root_id',root_id) if table=='official_act_intake' else ('schedule_key',key)
            self.assertEqual(1,db.execute(f'SELECT count(*) FROM public.dentro_iaia_{table} WHERE {field}=%s',(value,)).fetchone()[0])
