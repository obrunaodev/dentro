"""Verify publisher replay and link numbered corrections only to a proven local opening."""

from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, skipUnless

from rebuild.listings import range_dom_es, reader_act_evidence, reader_numbered_correction as correction
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.source_dom_es import ROOT
from rebuild.listings.test_source_dom_es import DAY, Publisher

SCOPE = 'municipal:legislative:32:3205002'
ISSUER = 'Câmara Municipal de Serra'
OPEN = ('AVISO DE ABERTURA DE CONCURSO PÚBLICO EDITAL Nº 17/2026. A Câmara Municipal de Serra, '
        'no uso de suas atribuições, torna pública a abertura do concurso público nº 17/2026, '
        'para provimento de cargos efetivos. Serra/ES, 12 de abril de 2026.')
UPDATE = ('Extrato do Edital de Retificação Nº 03. Concurso Público Nº 17/2026. A Câmara Municipal de Serra, '
          'por meio de seu Presidente, torna público o Edital de Retificação nº 3 do Concurso Público nº '
          '17/2026, que altera o edital de abertura. Serra/ES, 27 de abril de 2026.')


def fixture(directory, text=OPEN, blank_index=False, page=None):
    host = Publisher()
    if page is not None:
        host.override['pagina_inicial'] = page
    def network(url, method, body, headers, limit, deadline):
        raw = host.fetch(url, deadline).raw.replace(b'Lago', b'Serra')
        if blank_index:
            raw = raw.replace(b'pagina="2"', b'pagina=""')
        if 'publicacoes_ver_conteudo/' in url:
            raw = ('<html><body>'+text+'</body></html>').encode()
        return Response(url, raw, 200, {})
    root = dict(id='dom-es-fixture',kind='publication_directory',scope=SCOPE,branch='legislative')
    profile = dict(adapter='portal',protocol='dom-es-daily',hosts=['ioes.dio.es.gov.br'],
                   entity=dict(branch='legislative',city='Serra'))
    fetch = OfficialFetch(ROOT,profile,directory,monotonic()+20,network=network)
    payload = range_dom_es.scan(ROOT,DAY,fetch,profile,monotonic()+20)
    payload.update(root=root,root_url=ROOT,day=DAY.isoformat(),adapter='portal',requests=fetch.receipts)
    proof = dict(verification='dated_municipal_edition_and_original',root=ROOT,branch='legislative',city='Serra')
    return payload, dict(url=ROOT,root=root,profile=profile,publisher_evidence=proof)


class MunicipalIntakeTests(TestCase):
    def test_requires_recorded_edition_contents_metadata_original_and_current_issuer(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            payload, target = fixture(folder, blank_index=True)
            item, = payload['publications']
            verified = reader_act_evidence.replay(payload,item,folder,target)
            self.assertEqual(verified['identity']['identifier'],'17/2026')
            self.assertEqual(verified['identity']['signed_on'],'2026-04-12')
            for segment in ('edicoes_from_data','view_html_diario','publicacoes_ver_info','publicacoes_ver_conteudo'):
                other = deepcopy(payload)
                for r in other['requests']:
                    if segment in r['url']: r['parent']='https://wrong.example.br/'
                with self.assertRaises(ValueError):
                    reader_act_evidence.replay(other,item,folder,target)
            wrong = deepcopy(target)
            wrong['publisher_evidence']['city'] = 'Serra Dourada'
            with self.assertRaisesRegex(ValueError,'issuer'):
                reader_act_evidence.replay(payload,item,folder,wrong)
        with TemporaryDirectory() as temp:
            payload,_ = fixture(Path(temp),blank_index=True,page=7)
            self.assertEqual(payload['publications'], [])
            self.assertTrue(payload['gaps'])

    def test_correction_requires_the_same_authority_number_and_signing_location(self):
        source = dict(url='https://issuer.example/3',document_digest='a'*64,proof_id='b'*64)
        def parse(text):
            return correction.inspect(SCOPE,ISSUER,text,DAY,source)
        self.assertEqual(parse(UPDATE).identifier,'3/2026')
        for bad in (UPDATE.replace('Serra/ES','Serra/MG'), UPDATE+' Onde se lê: redação anterior.',
                    UPDATE.replace('que altera','que mantém'), UPDATE.replace('Câmara Municipal de Serra,','Câmara Municipal de Serrana,'),
                    UPDATE+' Outro Concurso Público 9/2026.', UPDATE.replace('nº 3 do Concurso', 'nº 4 do Concurso'),
                    UPDATE.replace('que altera', 'que não altera'), 'Aviso de suspensão. ' + UPDATE,
                    UPDATE.replace('A Câmara', 'Aviso de suspensão. A Câmara'),
                    UPDATE + 'Anexo. ' * 900 + 'Concurso Pu\u0301blico 9/2026.'):
            with self.subTest(bad=bad), self.assertRaises(ValueError): parse(bad)

    def test_correction_accepts_direct_changes_or_numbered_operative_articles(self):
        source = dict(url='https://issuer.example/3', document_digest='a'*64, proof_id='b'*64)
        for changes in ('que promove as seguintes alterações no edital',
                        'nos termos a seguir: Art. 1º Fica prorrogado o prazo do edital'):
            content = UPDATE.replace('que altera o edital', changes)
            item = correction.inspect(SCOPE, ISSUER, content, DAY, source)
            self.assertEqual((item.identifier, item.opening), ('3/2026', '17/2026'))

    @skipUnless(os.getenv('DENTRO_TEST_DISCOVERY_DSN'), 'isolated PostgreSQL required')
    def test_unique_retained_parent_and_replay_use_real_sql_and_same_contest(self):
        import psycopg
        from rebuild.catalog import reader_act_delivery, reader_numbered_parent as parents
        with TemporaryDirectory() as tmp, psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'],autocommit=True) as db, db.transaction(force_rollback=True):
            folder=Path(tmp)
            payload,target=fixture(folder)
            opening=reader_act_evidence.replay(payload,payload['publications'][0],folder,target)
            notice=correction.inspect(SCOPE,ISSUER,UPDATE,DAY,dict(opening['source'],url=opening['source']['url']+'/amendment'))
            with self.assertRaisesRegex(ValueError,'unresolved_opening'): parents.references(db,notice)
            stored=reader_act_delivery.publish(db,opening)
            parent=parents.references(db,notice)
            act=parents.materialize(notice,parent,folder)
            saved=reader_act_delivery.publish(db,act)
            replay=reader_act_delivery.publish(db,act)
            self.assertEqual((saved['contest_id'], replay['sequence']), (stored['contest_id'],saved['sequence']))
            self.assertEqual(replay['status'],'replayed')
            other=deepcopy(opening)
            other['identity']['signed_on']='2026-04-11'
            reader_act_delivery.publish(db,other)
            with self.assertRaisesRegex(ValueError,'Ambiguous'): parents.references(db,notice)
