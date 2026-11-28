"""Exercise CIGA capture replay and permanent municipal openings with annexes."""

from copy import deepcopy
from datetime import date
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, skipUnless
from uuid import uuid4

from rebuild.core.text import normalized
from rebuild.listings import range_ciga, reader_act_evidence, source_ciga
from rebuild.listings.national_source_leads import publisher_candidates
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.reader_municipal_opening import qualify
from rebuild.listings.test_ciga_window import listing
from rebuild.listings.test_municipal_archive_referrals import pdf


DAY = date(2026, 11, 24)
SCOPE = 'municipal:executive:42:4208906'


def fixture(folder, scope=SCOPE, *, lines=None, caption='Aviso'):
    route, = [r for r in publisher_candidates(scope) if r['provider'] == 'ciga']
    root = source_ciga.entity_root(route['entity_id'])
    act = source_ciga.ROOT + 'atos/9876'
    advertised = source_ciga.ROOT + 'arquivosbd/atos/file.pdf'
    label = route['label']
    body = pdf(lines if lines is not None else ['Edital n. 08/2026, de 24 de novembro de 2026.',
                'A ' + normalized(label) + ', no uso de suas atribuicoes,',
                'torna publica a abertura de concurso publico para cargos efetivos.'])
    query = source_ciga.search_url(root, DAY, DAY)
    listing_body = listing(label, DAY, DAY, 1, [(9876, DAY, label)]).replace(b'>Aviso</a>',('>'+caption+'</a>').encode())
    files = {root: b'<h1>Portal</h1>', query: listing_body,
             act: '<a href="/arquivosbd/atos/file.pdf">Salvar original</a>'.encode(), advertised: body}
    profile = dict(entity_label=label, entity_id=route['entity_id'], adapter='portal',
                   protocol='ciga-entity-daily', hosts=['diariomunicipal.sc.gov.br'])
    target = dict(root=dict(id='daily-test',scope=scope,kind='publication_directory',branch=route['branch']),
                  url=root,profile=profile,publisher_evidence={**route,'root':root,
                                                              'verification':'ciga_entity_and_dated_original'})
    fetch = OfficialFetch(root, profile, folder, monotonic()+20,
                          network=lambda url, *_, **kwargs: Response(url,files[url],200,{}))
    data = range_ciga.scan(root,DAY,fetch,profile,monotonic()+20)
    data.update(root=target['root'],root_url=root,day=DAY.isoformat(),adapter='portal',requests=fetch.receipts)
    return data, target


class CigaReplayTests(TestCase):
    def test_dedicated_final_result_pdf_uses_caption_from_the_verified_listing(self):
        scope = 'municipal:legislative:42:4208906'
        issuer, = [r['label'] for r in publisher_candidates(scope) if r['provider']=='ciga']
        lines = [normalized(issuer), 'CONCURSO PUBLICO - 001/2025', 'ORGANIZACAO: Provas',
                 'HOMOLOGACAO DO CONCURSO PUBLICO','Analista','Pagina 1 de 1']
        title = 'Homologação do Concurso Público 01/2025'
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            payload,target=fixture(folder,scope,lines=lines,caption=title)
            lead, = payload['publications']
            notice=reader_act_evidence.replay(payload,lead,folder,target)
            self.assertEqual((notice.identifier,notice.opening,notice.assess_finality),(title,'1/2025',True))

    def test_replays_exact_listing_issuer_pdf_and_page_from_retained_bytes(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            payload,target = fixture(folder)
            item, = payload['publications']
            act = reader_act_evidence.replay(payload,item,folder,target)
            self.assertEqual(act['identity']['identifier'],'8/2026')
            self.assertEqual(act['source']['document_digest'],item['doc_sha256'])
            for field,value in [('pdf_kind','publisher_signed_edition'),('edition_page',7),('doc_sha256','0'*64),
                                ('page_text_sha256','1'*64),('page',0),('resolved_original_url','https://else.invalid')]:
                altered = deepcopy(payload)
                lead = altered['publications'][0]
                lead[field] = value
                if field != 'page':
                    altered['original_documents'][0][field] = value
                with self.subTest(field=field),self.assertRaises(ValueError):
                    reader_act_evidence.replay(altered,lead,folder,target)
            for url in [target['url'],source_ciga.search_url(target['url'],DAY,DAY),item['url'],item['original_url']]:
                altered = deepcopy(payload)
                for capture in altered['requests']:
                    if capture['url'] == url: capture['parent'] = 'https://unrelated.invalid/'
                with self.subTest(url=url),self.assertRaises(ValueError):
                    reader_act_evidence.replay(altered,item,folder,target)
            other = deepcopy(target)
            other['root']['scope'] = 'municipal:executive:42:4205308'
            with self.assertRaises(ValueError):
                reader_act_evidence.replay({**payload,'root':other['root']},item,folder,other)

    def test_recognizes_same_numbered_opening_signed_before_annexes(self):
        heading = 'Edital de Concurso Público nº 03/2026. O Município de Exemplo, '
        declaration = ('torna público o Edital de Concurso Público nº 03/2026 de abertura de Concurso Público '
                       'destinado ao provimento de cargos efetivos do quadro permanente de pessoal do Município de Exemplo.')
        signature = '\fExemplo (SC), 24 de novembro de 2026.\nJoana Maria Silva\nPrefeita Municipal de Exemplo - SC'
        text = heading + ('nos termos da lei municipal, ' * 19) + declaration + signature + '\fANEXO I - Temas\n' + ('x ' * 3600)
        def classify(body):
            return qualify(SCOPE,'Prefeitura Municipal de Exemplo',body,DAY,
                           dict(url='https://diario.example.gov.br/open.pdf',document_digest='1'*64,proof_id='2'*64))
        self.assertEqual(classify(text)['identity']['signed_on'],'2026-11-24')
        for idx,invalid in enumerate((text.replace('03/2026 de abertura','04/2026 de abertura'),
                        text.replace('do Município de Exemplo.','do Município de Outra.'),
                        text.replace('Prefeita Municipal de Exemplo','Candidata'),
                        text.replace('Exemplo (SC), 24','Exemplo (MG), 24'),
                        text.replace(signature,'\fANEXO II - Modelo\n'+signature),
                        text.replace('cargos efetivos','contratação temporária'))):
            with self.subTest(case=idx),self.assertRaises(ValueError):
                classify(invalid)

    @skipUnless(os.getenv('DENTRO_TEST_CIGA_DSN'), 'Isolated PostgreSQL required')
    def test_requeue_preserves_attempts_and_only_rechecks_exact_unsupported_holds_once(self):
        import psycopg
        from rebuild.core.encoding import canonical, digest
        from rebuild.listings import daily_store, range_store
        from rebuild.listings.recheck_ciga_openings import UNSUPPORTED, recheck
        from rebuild.listings.source_url_registry import _record

        with TemporaryDirectory() as temp, psycopg.connect(os.environ['DENTRO_TEST_CIGA_DSN'], autocommit=True) as db:
            folder = Path(temp)
            scope = 'municipal:executive:42:4205308'
            payload, target = fixture(folder, scope)
            root = {**target['root'], 'id':'ciga-'+uuid4().hex}
            payload['root'] = root
            _record(db, [scope], 'diario', root['id'], DAY, target['url'], target['publisher_evidence'])
            daily_store.enroll(db, 'range', root['id'], {**target,'root':root}, DAY)
            inputs = digest(canonical([root, target['url'], target['profile'], DAY.isoformat()]))
            run = uuid4().hex*2
            range_store.commit(db, run, root['id'], DAY, 1, inputs, payload)
            db.execute("UPDATE dentro_iaia_official_act_intake SET state='held',tries=1,reason=%s WHERE run_id=%s",
                       (UNSUPPORTED,run))
            self.assertEqual(recheck(db, folder, DAY)['queued'], 0)
            self.assertEqual(recheck(db, folder, DAY, apply=True)['queued'], 1)
            self.assertEqual(recheck(db, folder, DAY, apply=True)['queued'], 0)
            self.assertEqual(db.execute('SELECT state,tries FROM dentro_iaia_official_act_intake WHERE run_id=%s',
                                        (run,)).fetchall(), [('pending',1)])
            for reason, tries, queued in (('unverified authority', 1, 0),
                        ('A unique original opening heading is required', 5, 0),
                        ('Article lacks an operative original opening declaration', 2, 1)):
                db.execute("UPDATE dentro_iaia_official_act_intake SET state='held',tries=%s,reason=%s WHERE run_id=%s",
                           (tries,reason,run))
                self.assertEqual(recheck(db, folder, DAY, apply=True)['queued'], queued)
                self.assertEqual(db.execute('SELECT tries FROM dentro_iaia_official_act_intake WHERE run_id=%s',
                                            (run,)).fetchone(), (tries,))
