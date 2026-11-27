"""Replay municipal finality through retained originals and a real signed outbox."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from rebuild.catalog import act_intake, reader_act_delivery, reader_numbered_parent
from rebuild.catalog.municipal_finality_recheck import recheck_one
from rebuild.institutions.source import canonical, digest
from rebuild.listings import ciga_window_projection as projection, reader_act_evidence, source_ciga
from rebuild.listings.national_source_leads import publisher_candidates
from rebuild.listings.range_http import retain
from rebuild.listings.reader_ciga_notices import _party
from rebuild.listings.source_url_registry import _record
from rebuild.listings.test_ciga_open_data import ACT, DAY, fixture
from rebuild.listings.test_ciga_window import listing
from rebuild.listings.test_reader_ciga_finality import ANNEX, ORDER, TITLE


def xhtml(text):
    return ('<html><body>' + ''.join('<p>'+line+'</p>' for line in text.splitlines()) + '</body></html>').encode()


def archive(folder, target, text, title):
    label = target['profile']['entity_label']
    url = source_ciga.ROOT+'atos/'+ACT['codigo']
    raw, resource, package = fixture({'autopublicacoes': [dict(ACT, entidade=label, titulo=title, texto=xhtml(text).decode())]})
    package['name'] = DAY.strftime('domsc-publicacoes-de-%m-%Y')
    descriptor = dict(url='https://dados.ciga.sc.gov.br/api/3/action/package_show?id='+package['name'],
                      parent=None, method='GET', status=200, sha256=retain(folder,canonical(dict(success=True,result=package))))
    retain(folder, raw)
    page = listing(label,DAY,DAY,1,[(int(ACT['codigo']),DAY,label)]).replace(b'>Aviso<', b'>'+title.encode()+b'<')
    page_digest = retain(folder,page)
    manifest = dict(protocol='ciga_complete_window_v1',root=target['url'],issuer=label,start=str(DAY),end=str(DAY),
                    total=1,acts={url:str(DAY)},pages=[dict(url=source_ciga.search_url(target['url'],DAY,DAY),sha256=page_digest)])
    rows = projection.listing_rows(manifest, folder)
    items = projection.match_resources(rows, [resource], folder)
    return projection.payload_for_day(target,retain(folder,canonical(manifest)),DAY,rows,items,[resource],descriptor)


@skipUnless(os.getenv('DENTRO_TEST_CIGA_DSN'), 'Isolated PostgreSQL required')
class RecheckMunicipalFinalityTests(TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ['DENTRO_TEST_CIGA_DSN'], autocommit=True)
        self.addCleanup(self.db.close)
        self.enterContext(self.db.transaction(force_rollback=True))
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        scope = 'municipal:legislative:42:4200556'
        route, = [r for r in publisher_candidates(scope) if r['provider']=='ciga']
        root = dict(scope=scope, id='ciga-'+uuid4().hex, kind='publication_directory', branch='legislative')
        url = source_ciga.entity_root(route['entity_id'])
        self.target = dict(root=root, url=url, profile=dict(adapter='portal', protocol='ciga-entity-daily',
                           entity_id=route['entity_id'], entity_label=route['label']),
                           publisher_evidence={**route, 'root':url, 'verification':'ciga_entity_and_dated_original'})
        _record(self.db,[scope],'diario',root['id'],DAY,url,self.target['publisher_evidence'])
        self.db.execute("""INSERT INTO dentro_iaia_source_recheck_schedule
            (schedule_key,kind,target,first_day,due_day,available_at) VALUES (%s,'range',%s,%s,%s,now())""",
            (digest(canonical(['range',root['id']])), Jsonb(self.target), DAY, DAY))
        party = _party(scope, route['label'])
        identity = dict(kind='edital', issuer_id=party['institution_id'], signed_on='2025-02-01', identifier='1/2025')
        self.parent = dict(identity=identity, beneficiary=party, references=[], lifecycle='edital_published',
                           published_on='2025-02-02', facts={}, source=dict(url=source_ciga.ROOT+'atos/12345',
                           document_digest=retain(self.folder,xhtml(ANNEX)), proof_id='e'*64))
        self.contest = reader_act_delivery.publish(self.db,self.parent)['contest_id']
        self.body = ORDER.replace('Rio Claro','Águas Frias').replace('2026','2025')
        self.title = TITLE.replace('2026','2025')

    def receipt(self, text, title):
        payload = archive(self.folder, self.target, text, title)
        payload['reader_publications'] = [0]
        root = self.target['root']
        key = (uuid4().hex*2, root['id'], DAY, 1, 0)
        inp = digest(canonical([root,self.target['url'],self.target['profile'],str(DAY)]))
        self.db.execute("""INSERT INTO dentro_iaia_date_range_checkpoint
            (run_id,root_id,publication_day,attempt,input_digest,receipt_digest,payload) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (*key[:4],inp,digest(canonical(payload)),Jsonb(payload)))
        self.db.execute("""INSERT INTO dentro_iaia_official_act_intake (run_id,root_id,publication_day,attempt,ordinal)
            VALUES (%s,%s,%s,%s,%s)""",key)
        return key,payload

    def job(self,key):
        return self.db.execute('SELECT state,reason,tries,available_at,claim_token,lifecycle_sequence '
                               'FROM dentro_iaia_official_act_intake WHERE '+act_intake._KEY,key).fetchone()

    def history(self):
        return [r[0] for r in self.db.execute('SELECT envelope FROM dentro_iaia_official_act_outbox '
                    'WHERE contest_id=%s ORDER BY revision',(self.contest,)).fetchall()]

    def test_active_claim_and_unqualified_hold_preserve_queue_and_history(self):
        key,_ = self.receipt(self.body.replace('Fica homologado','Fica suspenso'),self.title)
        self.db.execute("UPDATE dentro_iaia_official_act_intake SET claim_token=%s,available_at=now()+interval '2 minutes' "
                        "WHERE "+act_intake._KEY,(uuid4(),*key))
        original,history = self.job(key),self.history()
        self.assertEqual(recheck_one(self.db,key,self.folder,apply=True)['status'],'busy')
        self.assertEqual(self.job(key),original)
        self.db.execute("UPDATE dentro_iaia_official_act_intake SET claim_token=NULL,state='held',tries=5,reason='partial' "
                        "WHERE "+act_intake._KEY,key)
        held = self.job(key)
        self.assertEqual(recheck_one(self.db,key,self.folder,apply=True)['status'],'unqualified')
        self.assertEqual((self.job(key),self.history()),(held,history))

    def test_eligible_held_and_pending_receipts_can_deliver_only_once(self):
        for state in ('held','pending'):
            with self.subTest(state=state), self.db.transaction(force_rollback=True):
                key,_ = self.receipt(self.body,self.title)
                self.db.execute('UPDATE dentro_iaia_official_act_intake SET state=%s,reason=%s,tries=3 WHERE '+act_intake._KEY,
                                (state,'unresolved_opening_anchor',*key))
                old,history = self.job(key),self.history()
                self.assertEqual(recheck_one(self.db,key,self.folder)['status'],'verified')
                self.assertEqual((self.job(key),self.history()),(old,history))
                saved = recheck_one(self.db,key,self.folder,apply=True)
                self.assertEqual(saved['status'],'queued')
                new,all_revisions = self.job(key),self.history()
                self.assertEqual(new,('delivered_to_outbox',None,3,old[3],None,saved['sequence']))
                self.assertEqual(all_revisions[:-1],history)
                self.assertEqual(all_revisions[-1]['payload']['lifecycle'],'finalized')
                self.assertEqual(recheck_one(self.db,key,self.folder,apply=True),dict(saved,status='replayed'))
                self.assertEqual((self.job(key),self.history()),(new,all_revisions))

    def test_previously_delivered_receipt_retains_its_original_sequence_after_enrichment(self):
        key,payload = self.receipt(self.body,self.title)
        notice = reader_act_evidence.replay(payload,payload['publications'][0],self.folder,self.target)
        act = reader_numbered_parent.materialize(notice,self.parent,self.folder)
        old = reader_act_delivery.publish(self.db,dict(act,facts={}))
        self.db.execute("UPDATE dentro_iaia_official_act_intake SET state='delivered_to_outbox',lifecycle_sequence=%s "
                        "WHERE "+act_intake._KEY,(old['sequence'],*key))
        job,history = self.job(key),self.history()
        updated = recheck_one(self.db,key,self.folder,apply=True)
        self.assertEqual((updated['status'],updated['revision']),('queued',3))
        self.assertEqual(self.history()[:-1],history)
        self.assertEqual(self.job(key),job)
        self.assertEqual(recheck_one(self.db,key,self.folder,apply=True),dict(updated,status='replayed'))

    def test_alias_cannot_approve_original_with_different_caption_and_source(self):
        key,payload = self.receipt(self.body,self.title)
        notice = reader_act_evidence.replay(payload,payload['publications'][0],self.folder,self.target)
        act = reader_numbered_parent.materialize(notice,self.parent,self.folder)
        original = dict(act,facts={},identity=dict(act['identity'],identifier='Outra publicação'),
                        source=dict(act['source'],url=source_ciga.ROOT+'atos/7791',proof_id='b'*64))
        reader_act_delivery.publish(self.db,original)
        job,history = self.job(key),self.history()
        with self.assertRaisesRegex(ValueError,'own verified'):
            recheck_one(self.db,key,self.folder,apply=True)
        self.assertEqual((self.job(key),self.history()),(job,history))

    def test_failed_receipt_update_rolls_back_new_signed_revision(self):
        key,_ = self.receipt(self.body,self.title)
        job,history = self.job(key),self.history()
        # Exercise a database failure after the outbox write inside the rollback-only fixture.
        self.db.execute(sql.SQL("""ALTER TABLE dentro_iaia_official_act_intake ADD CONSTRAINT test_receipt_failure
            CHECK (run_id <> {} OR state <> 'delivered_to_outbox') NOT VALID""").format(sql.Literal(key[0])))
        with self.assertRaises(psycopg.errors.CheckViolation):
            recheck_one(self.db,key,self.folder,apply=True)
        self.assertEqual((self.job(key),self.history()),(job,history))
