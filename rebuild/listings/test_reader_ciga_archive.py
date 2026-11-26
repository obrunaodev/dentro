"""Validate independent issuer, archive, article and parent identity boundaries."""
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from rebuild.institutions.source import canonical, digest
from rebuild.listings import ciga_open_data, reader_ciga_archive, reader_ciga_notices, source_ciga
from rebuild.listings.national_source_leads import publisher_candidates
from rebuild.listings.range_http import retain
from rebuild.listings.test_ciga_open_data import ACT, DAY, fixture
from rebuild.listings.test_ciga_window import listing


def archived_fixture(folder):
    scope='municipal:executive:42:4208906'
    route,=[r for r in publisher_candidates(scope) if r['provider']=='ciga']
    label=route['label']; root=source_ciga.entity_root(route['entity_id'])
    target=dict(url=root,root=dict(scope=scope),profile=dict(entity_id=route['entity_id'],entity_label=label),
                publisher_evidence={**route,'root':root,'verification':'ciga_entity_and_dated_original'})
    document={**ACT,'entidade':label,'titulo':'Aviso'}
    data,resource,package=fixture({'autopublicacoes':[document]})
    package['name']=DAY.strftime('domsc-publicacoes-de-%m-%Y')
    dataset=canonical(dict(success=True,result=package)); dataset_sha=retain(folder,dataset)
    api=ciga_open_data.ORIGIN+'/api/3/action/package_show?id='+package['name']
    q=source_ciga.search_url(root,DAY,DAY)
    listed=listing(label,DAY,DAY,1,[(int(ACT['codigo']),DAY,label)])
    lsha=retain(folder,listed);url=source_ciga.ROOT+'atos/'+ACT['codigo']
    manifest=dict(protocol='ciga_complete_window_v1',root=root,issuer=label,start=str(DAY),end=str(DAY),
                  acts={url:str(DAY)},pages=[dict(url=q,sha256=lsha)])
    official=dict(id=ACT['codigo'],url=url,title='Aviso',issuer=label,date=str(DAY),listing_sha256=lsha)
    result=ciga_open_data.verify_act(official,resource,data)
    item=dict(kind='ciga_open_data',url=url,title='Aviso',date=str(DAY),original_format='publisher_embedded_xhtml',
              resource_url=resource['url'],original_url=result['original_url'],doc_sha256=retain(folder,data),listing_sha256=lsha,
              source_row_sha256=result['source_row_sha256'],page_text_sha256=retain(folder,result['text'].encode()),
              original_xhtml_sha256=retain(folder,document['texto'].encode()))
    requests=[dict(url=api,parent=None,method='GET',status=200,sha256=dataset_sha),
              dict(url=resource['url'],parent=api,method='GET',status=200,sha256=resource['sha256'])]
    payload=dict(issuer_window_sha256=retain(folder,canonical(manifest)),day=str(DAY),requests=requests,
                 ciga_dataset_sha256=dataset_sha,original_documents=[item],publications=[item])
    return payload,item,target


class CigaArchiveReader(TestCase):
    def test_exact_per_act_bytes_and_both_independent_routes_are_required(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp);payload,item,target=archived_fixture(folder)
            issuer,body,source=reader_ciga_archive.reconstruct(payload,item,folder,target)
            self.assertEqual((issuer,body,source['document_digest']), (target['profile']['entity_label'],
                'Cargo técnico\nR$ 900',item['original_xhtml_sha256']))
            self.assertNotEqual(source['document_digest'],item['doc_sha256'])
            for change in ('wrong_title','foreign_zip','wrong_rendering','missing_bytes','redirected_receipt'):
                with self.subTest(change=change),self.assertRaises(ValueError):
                    p=deepcopy(payload); original=p['publications'][0]
                    if change=='wrong_title': original['title']='Outro edital'
                    if change=='foreign_zip': p['requests'][1]['parent']='https://elsewhere.invalid/'
                    if change=='wrong_rendering': original['original_url']='https://diariomunicipal.sc.gov.br/arquivosbd/atos/other.pdf'
                    if change=='missing_bytes': original['original_xhtml_sha256']=item['doc_sha256']
                    if change=='redirected_receipt': p['requests'][0]['url']='https://elsewhere.invalid/'
                    reader_ciga_archive.reconstruct(p,original,folder,target)

    def test_numbered_amendment_targets_an_existing_opening_without_closing_it(self):
        day=date(2025,6,20); scope='municipal:legislative:42:4208906'
        text=('CONCURSO PÚBLICO - EDITAL 007/2025 – CÂMARA MUNICIPAL DE EXEMPLO\n'
              'RETIFICAÇÃO 03 DO EDITAL\nA CÂMARA MUNICIPAL DE EXEMPLO, por meio de sua Presidente, '
              'torna público aos interessados neste Concurso Público que, nesta data, fica retificado '
              'o Edital de Concurso Público 007/2025, em razão da anulação parcial das provas.\n'
              'Exemplo/SC, 19 de junho de 2025.\nMaria Silva\nPresidente da Câmara Municipal')
        source=dict(url=source_ciga.ROOT+'atos/34567',proof_id='a'*64,document_digest='b'*64)
        notice=reader_ciga_notices.inspect(scope,'Câmara de Vereadores de Exemplo',text,day,source)
        self.assertEqual((notice.kind,notice.opening,notice.signed),('retificacao','7/2025',date(2025,6,19)))
        for change in (text.replace('fica retificado','não fica retificado'),
                       text.replace('A CÂMARA MUNICIPAL DE EXEMPLO,','A CÂMARA MUNICIPAL DE OUTRO,'),
                       text+'\nRetifica o Edital de Concurso Público 008/2025.'):
            self.assertIsNone(reader_ciga_notices.inspect(scope,'Câmara de Vereadores de Exemplo',change,day,source))

    def test_posting_requires_full_concurso_reference_same_employer_and_phase(self):
        text=('CÂMARA MUNICIPAL DE EXEMPLO - CONCURSO PÚBLICO 002/2025\n'
              'HOMOLOGAÇÃO DAS INSCRIÇÕES\nRelação de candidatos inscritos para Analista.')
        source=dict(url=source_ciga.ROOT+'atos/900',proof_id='4'*64,document_digest='a'*64)
        args=('municipal:legislative:42:4208906','Câmara de Vereadores de Exemplo')
        def inspect(value):
            return reader_ciga_notices.inspect(*args,value,DAY,source,publisher_title='Edital de homologação das inscrições')
        notice=inspect(text)
        self.assertEqual((notice.kind,notice.opening,notice.signed),('publicacao','2/2025',DAY))
        for invalid in (text.replace('EXEMPLO','OUTRO'),text+'\nConcurso público 003/2025.',
                        text.replace('HOMOLOGAÇÃO DAS INSCRIÇÕES','Pregão eletrônico'),
                        text+'\nProcesso seletivo simplificado.',
                        text.replace('DE EXEMPLO','DE OUTRO')+'\nCópia para a Câmara Municipal de Exemplo.'):
            self.assertIsNone(inspect(invalid))


class ExistingCigaReceipt(TestCase):
    def test_scoped_retry_preserves_other_claims_and_republication_reuses_the_parent(self):
        import os
        if not (dsn := os.getenv('DENTRO_TEST_CIGA_DSN')):
            self.skipTest('Isolated PostgreSQL required')
        from uuid import uuid4
        import psycopg
        from rebuild.catalog import act_intake, reader_act_delivery
        from rebuild.listings import daily_store, range_store
        from rebuild.listings.test_reader_ciga import fixture as municipal_fixture, DAY as stamp
        from rebuild.listings.source_url_registry import _record

        with TemporaryDirectory() as tmp, psycopg.connect(dsn,autocommit=True) as db:
            folder=Path(tmp);scope='municipal:executive:42:4205308'
            payload,target=municipal_fixture(folder,scope)
            root={**target['root'],'id':'ciga-'+uuid4().hex}
            payload['root']=root
            _record(db,[scope],'diario',root['id'],stamp,target['url'],target['publisher_evidence'])
            daily_store.enroll(db,'range',root['id'],{**target,'root':root},stamp)
            ih=digest(canonical([root,target['url'],target['profile'],str(stamp)]))
            run=uuid4().hex*2; range_store.commit(db,run,root['id'],stamp,1,ih,payload)
            key=(run,root['id'],stamp,1,0)
            with db.transaction(force_rollback=True):
                db.execute('UPDATE public.dentro_iaia_official_act_intake SET state=\'held\',reason=%s,tries=1 WHERE '+act_intake._KEY,
                           ('CIGA page does not belong to a retained dated original',*key))
                for invalid in (None, (run,'another-provider',stamp,1,0), (run,root['id'],stamp,-1,0)):
                    with self.assertRaises(ValueError):
                        act_intake._claim(db,invalid,True)
                self.assertIsNone(act_intake._claim(db,(*key[:-1],1),True))
                self.assertIsNotNone(act_intake._claim(db,key,True))
                self.assertIsNone(act_intake._claim(db,key,True))
                self.assertEqual(db.execute('SELECT tries FROM public.dentro_iaia_official_act_intake WHERE '+act_intake._KEY,key).fetchone(),(1,))

                party=reader_ciga_notices._party(scope,'Prefeitura Municipal de Exemplo')
                source=dict(url=source_ciga.ROOT+'atos/711',document_digest='a'*64,proof_id='b'*64)
                opening=dict(identity=dict(issuer_id=party['institution_id'],kind='edital',identifier='5/2025',
                                signed_on='2025-04-01'),references=[],beneficiary=party,lifecycle='edital_published',
                            published_on='2025-04-02',source=source,facts={})
                owner=reader_act_delivery.publish(db,opening)
                second=dict(url=source_ciga.ROOT+'atos/712',document_digest='c'*64,proof_id='d'*64)
                notice=dict(identity=dict(issuer_id=party['institution_id'],kind='publicacao',identifier='Resultado',
                                signed_on='2025-06-19'),references=[opening['identity']],beneficiary=party,lifecycle=None,
                            published_on='2025-06-19',source=second,facts={})
                first=reader_act_delivery.publish(db,notice)
                copy=deepcopy(notice);copy['source']['url']=source_ciga.ROOT+'atos/713'
                copy['identity'].update(identifier='Republicação do resultado',signed_on='2025-06-20')
                copy['published_on']='2025-06-20'
                again=reader_act_delivery.publish(db,copy)
                self.assertEqual(first['contest_id'],owner['contest_id'])
                self.assertEqual((again['status'],again['revision'],again['sequence']),('replayed',first['revision'],first['sequence']))
                changed=deepcopy(copy);changed['source']['document_digest']='e'*64
                fresh=reader_act_delivery.publish(db,changed)
                self.assertEqual(fresh['revision'],again['revision']+1)
