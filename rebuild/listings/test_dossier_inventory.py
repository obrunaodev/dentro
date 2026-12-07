"""Verify exact manifest continuations and durable versioned acquisition."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, skipUnless

import psycopg

from rebuild.catalog.act_delivery import publish_act
from rebuild.events.test_act_snapshots import evidence
from rebuild.core.encoding import canonical, digest
from rebuild.listings import dossier_events, dossier_inventory, dossier_inventory_store, dossier_manifest
from rebuild.transport.http import Response, SourceFailure
from rebuild.listings.range_ibgp_status import HOME
from rebuild.listings.test_dossier_events import EVENT, GAZETTE, NOTICE, Network, event_rows, html
from rebuild.listings.range_trt10_organizer import API, CDN


DB = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')
CURRENT = 'https://novo.ibgpconcursos.com.br/'
IBGP = CURRENT + 'concurso.jsp?cod=708'
SCRIPT = CURRENT + 'js/concurso2.js'
REST_SCRIPT = CURRENT + 'js/RestCandidato.js'
DETAIL = CURRENT + 'rest/concurso/708'
TAB = CURRENT + 'rest/concurso/editais/708'
ALIAS = CDN + 'concursos/IE_EVENT/arquivos/'
PDF = b'%PDF-1.4\nexample\n%%EOF'
FIXTURE = b'''<script src="js/concurso2.js"></script><script src="js/RestCandidato.js"></script>
<script>function listaEditais() {
  objConcurso.listaEditais(concurso.id,function(result){
    str+="rest/concurso/download/edital/"+c.id+"/?file=site/anexos/"+ concurso.id +"/"+c.nomeReal+"";
  });
}
</script>'''


def _json(url, body, **headers):
    return Response(url, canonical(body), 200, {'content-type': 'application/json', **headers})


def _ibgp_responses(title):
    body = b'''this.path = this.url + "concurso/";
               this.get = function(id,sucesso,erro){this.getRest(this.path+id,null,sucesso,erro);}
               this.listaEditais = function(id,sucesso,erro){
                 this.getRest(this.path+"editais/"+id,null,sucesso,erro,false);
               }
               this.listaInscricoesEmAndamento = function(sucesso,erro) {
                 this.getRest(this.path+"emAndamento",null,sucesso,erro,false);
               }
               this.listaInscricoesEncerradas = function(sucesso,erro) {
                 this.getRest(this.path+"encerradas",null,sucesso,erro,false);
               }'''
    ongoing = CURRENT + 'rest/concurso/emAndamento'
    closed = CURRENT + 'rest/concurso/encerradas'
    return {IBGP: Response(IBGP, FIXTURE, 200, {'content-type': 'text/html'}),
            CURRENT: html(CURRENT, '<script src="js/concurso2.js"></script><script src="js/RestCandidato.js"></script>'),
            HOME: html(HOME, f'<script>window.location.href = "{CURRENT}"</script>'),
            SCRIPT: Response(SCRIPT, body, 200, {}),
            REST_SCRIPT: Response(REST_SCRIPT, b'this.url = "rest/";', 200, {}),
            DETAIL: _json(DETAIL, {'id': 708, 'nome': title, 'exibirSite': True}),
            ongoing: _json(ongoing, [{'id': 708, 'nome': title, 'tipo': {'nome': 'CONCURSO PÚBLICO'}}]),
            closed: _json(closed, [])}


class ManifestTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.proof = {'event': {'organizer': 'ibgp', 'id': 708, 'url': IBGP, 'title': 'Hospital'}}
        self.network = Network(_ibgp_responses('Hospital'))

    def _page(self, route):
        return dossier_manifest.manifest(self.proof, route, self.directory, time.monotonic()+2, self.network)

    def test_exact_pagination_keeps_undated_event_attachment_and_rejects_cross_event(self):
        second = TAB + '?page=2'
        self.network.responses[TAB] = _json(TAB, [{'id': 21, 'nome': 'Primeiro', 'nomeReal': 'um.pdf'}],
                                            link='<?page=2>; rel="next"')
        self.network.responses[second] = _json(second, [{'id': 22, 'nome': 'Segundo', 'nomeReal': 'dois.pdf'}],
                                              link='<../editais/709?page=3>; rel="next"')
        first = self._page({'tab': 'editais', 'page': 1})
        self.assertEqual(first['next'], second)
        self.assertIsNone(first['entries'][0]['listed_on'])
        follow = self._page({'tab': 'editais', 'page': 2, 'url': first['next']})
        self.assertTrue(follow['entries'][0]['url'].endswith('/22/?file=site/anexos/708/dois.pdf'))
        self.assertEqual(follow['gaps'], ['inventory_pagination_scope_unverified'])
        unverified = self._page({'tab': 'editais', 'page': 2, 'url': second.replace('708', '709')})
        self.assertEqual(unverified['gaps'], ['inventory_pagination_cursor_unverified'])
        self.assertNotIn(second.replace('708', '709'), self.network.calls)

    def test_denied_tab_gets_its_own_receipt(self):
        self.network.responses[TAB] = Response(TAB, b'', 403, {})
        receipt = self._page({'tab': 'editais', 'page': 1})
        self.assertEqual(receipt['gaps'], ['http_403'])
        self.assertEqual(receipt['receipts'][-1]['status'], 403)


class _FixtureObjects:
    def __init__(self):
        # Approved act originals retained at acceptance, kept apart from the attachments inventory stores.
        self.objects, self.retained = {}, {}

    def ensure_spooled(self, spool, *, deadline):
        self.objects.setdefault(spool.content_digest, b''.join(spool.chunks(deadline)))

    def ensure_html(self, body):
        checksum = digest(body)
        self.objects.setdefault(checksum, body)
        return checksum

    def read(self, checksum):
        return self.retained.get(checksum)


class AttachmentTests(TestCase):
    def test_cross_event_redirect_and_html_masquerading_as_pdf_are_gaps(self):
        with TemporaryDirectory() as artifacts:
            source = ALIAS + 'proof.pdf'
            outsider = source.replace('IE_EVENT', 'OTHER')
            item = ('arquivosEdital', 1, 1, {'url': source, 'format': 'pdf'}, 0, {'url': API + '/IE_EVENT'})
            network = Network({source: Response(source, b'', 302, {'location': outsider})})
            objects = _FixtureObjects()
            state, receipt = dossier_inventory._download(item, artifacts, time.monotonic()+2, objects, network)
            self.assertEqual((state, receipt['issue']), ('gap','inventory_attachment_redirect_unverified'))
            self.assertEqual(network.calls, [source])
            network.responses[source] = html(source, '<html>Login</html>')
            state, receipt = dossier_inventory._download(item, artifacts, time.monotonic()+2, objects, network)
            self.assertEqual((state, receipt['issue']), ('gap','inventory_attachment_media_unverified'))
            self.assertFalse(objects.objects)

    def test_ifmg_file_link_follows_only_its_signed_bucket_object(self):
        # The redirect IFMG's arquivo.php answered on 2026-12-07, with the signature shortened.
        source = 'https://concursos.ifmg.edu.br/arquivo.php?file=edital/1/47/9447d057f63c9b2a80567f909490307c.pdf'
        signed = ('https://s3.sa-east-1.amazonaws.com/cdn.concursos.ifmg.edu.br/edital/1/47/'
                  '9447d057f63c9b2a80567f909490307c.pdf?X-Amz-Content-Sha256=UNSIGNED-PAYLOAD&X-Amz-Algorithm='
                  'AWS4-HMAC-SHA256&X-Amz-Credential=AKIAEXAMPLE%2F20261207%2Fsa-east-1%2Fs3%2Faws4_request&X-Amz-Date='
                  '20261207T002648Z&X-Amz-SignedHeaders=host&X-Amz-Expires=600&X-Amz-Signature=91eff9bc')
        other = signed.replace('9447d057f63c9b2a80567f909490307c', '538a2e7e5b91430d0a8e8b72df65a755')
        parent = {'url': 'https://portal.concursos.ifmg.edu.br/edital/ver/47'}
        item = ('documents', 1, 1, {'url': source, 'format': 'pdf'}, 0, parent)
        with TemporaryDirectory() as artifacts:
            rewritten = (other, signed + '&response-content-type=text/html', signed.replace('sa-east-1.', 'us-east-1.'))
            for target in rewritten:
                network = Network({source: Response(source, b'', 302, {'location': target})})
                state, receipt = dossier_inventory._download(item, artifacts, time.monotonic()+2, _FixtureObjects(),
                                                             network)
                self.assertEqual((state, receipt['issue'], network.calls),
                                 ('gap', 'inventory_attachment_redirect_unverified', [source]))
            objects = _FixtureObjects()
            network = Network({source: Response(source, b'', 302, {'location': signed}),
                               signed: Response(signed, PDF, 200, {'content-type': 'application/pdf'})})
            state, receipt = dossier_inventory._download(item, artifacts, time.monotonic()+2, objects, network)
            self.assertEqual((state, receipt['sha256'], network.calls), ('acquired', digest(PDF), [source, signed]))
            self.assertEqual(list(objects.objects.values()), [PDF])


class _InterruptingNetwork(Network):
    def __call__(self, url, method, body, headers, allowance, deadline):
        if self.responses[url] is None:
            self.calls.append(url)
            raise SourceFailure('incomplete_response')
        return super().__call__(url, method, body, headers, allowance, deadline)


@skipUnless(DB, 'Isolated migrated iaia database required')
class InventoryPersistenceTests(TestCase):
    def _publish(self, connection, *, url=EVENT, notice=NOTICE):
        act = evidence(17, stage='edital_published')
        act['identity']['kind'] = 'edital'
        act['beneficiary']['name'] = 'Instituto Exemplo'
        article = html(GAZETTE, '<article id="materia"><div class="detalhes-dou">Publicado em: 01/07/2026 | '
                       'Edição: 1 | Seção: 3 | Página: 1 Órgão: Instituto Exemplo</div>'
                       f'<div class="texto-dou">{notice} <a href="{url}">Banca</a></div>'
                       '<div class="informacao-conteudo-dou">Este conteúdo não substitui o publicado na versão '
                       'certificada.</div><a id="versao-certificada" href="/pagina">Original</a></article>')
        act['source'].update(url=GAZETTE, document_digest=digest(article.raw))
        return publish_act(connection, act)['contest_id'], article

    def _resolve(self, connection, artifacts, objects):
        contest, article = self._publish(connection)
        objects.retained[digest(article.raw)] = article.raw
        responses = event_rows(issuer='Instituto Exemplo')
        data_url = API + '/IE_EVENT'
        payload = json.loads(responses[data_url].raw)
        payload['arquivosEdital'][0]['nomeArquivo'] = 'original.pdf'
        payload['arquivosEdital'][0]['isGuid'] = False
        payload['arquivosGabarito'] = [
            {'descricaoArquivo': 'Outro vínculo', 'nomeArquivo': 'duplicate.pdf', 'isGuid': False},
            {'descricaoArquivo': 'Vedado', 'nomeArquivo': 'denied.pdf', 'isGuid': False}]
        network = _InterruptingNetwork({**responses, data_url: _json(data_url, payload),
                                        ALIAS+'original.pdf': None,
                                        ALIAS+'duplicate.pdf': Response(ALIAS+'duplicate.pdf', PDF, 200,
                                                                         {'content-type': 'application/pdf'}),
                                        ALIAS+'denied.pdf': Response(ALIAS+'denied.pdf', b'', 403, {})})
        state = dossier_events.run_one(connection, artifacts, objects, [], contest_id=contest, network=network)
        self.assertEqual(state['state'], 'event_resolved')
        return contest, network

    def test_interrupted_download_recovers_and_changed_url_keeps_both_digests(self):
        with (psycopg.connect(DB, autocommit=True) as db, db.transaction(force_rollback=True),
              TemporaryDirectory() as artifacts):
            objects = _FixtureObjects()
            contest, network = self._resolve(db, artifacts, objects)

            def step(*, reobserve=False):
                return dossier_inventory.run_one(db, artifacts, objects, contest_id=contest,
                                                 reobserve=reobserve, network=network)['state']

            self.assertEqual([step(), step(), step(), step(), step()],
                             ['inventorying', 'inventorying', 'inventorying', 'inventorying', 'idle'])
            self.assertEqual(len(objects.objects), 1)
            original = ALIAS+'original.pdf'
            network.responses[original] = Response(original, PDF, 200, {'content-type': 'application/pdf'})
            for table in ('scan', 'attachment'):
                db.execute(f'''UPDATE public.dentro_iaia_dossier_inventory_{table}
                    SET next_attempt=clock_timestamp() WHERE contest_id=%s''', (contest,))
            self.assertEqual(step(), 'partial')
            self.assertEqual(network.calls.count(ALIAS+'duplicate.pdf'), 1)
            self.assertEqual(network.calls.count(original), 2)
            attempts, = db.execute('''SELECT result->'attempts' FROM public.dentro_iaia_dossier_inventory_attachment
                WHERE contest_id=%s AND source_url=%s''', (contest, original)).fetchone()
            self.assertEqual([attempt.get('issue') for attempt in attempts], ['incomplete_response', None])
            mutation = PDF.replace(b'example', b'changed')
            network.responses[original] = Response(original, mutation, 200, {'content-type': 'application/pdf'})
            self.assertEqual(step(), 'idle')
            db.execute("""UPDATE public.dentro_iaia_dossier_inventory_scan
                SET finished_at=clock_timestamp()-interval '25 hours' WHERE contest_id=%s""", (contest,))
            self.assertEqual([step(), step(), step(), step()],
                             ['inventorying', 'inventorying', 'inventorying', 'partial'])
            versions = db.execute('''SELECT observation,source_url,content_digest,state,listing->>'listed_on'
                FROM public.dentro_iaia_dossier_inventory_attachment WHERE contest_id=%s
                ORDER BY observation,source_url''', (contest,)).fetchall()
            self.assertEqual({v[2] for v in versions if v[1] == original}, {digest(PDF), digest(mutation)})
            self.assertEqual(len([v for v in versions if v[2] == digest(PDF)]), 3)
            self.assertEqual([v[3] for v in versions if v[1].endswith('denied.pdf')], ['gap', 'gap'])
            self.assertTrue(all(v[4] is None for v in versions))
            self.assertEqual(len(objects.objects), 2)

    def test_new_generation_fences_inventory_saved_under_previous_event(self):
        with (psycopg.connect(DB, autocommit=True) as db, db.transaction(force_rollback=True),
              TemporaryDirectory() as artifacts):
            contest, _ = self._resolve(db, artifacts, _FixtureObjects())
            scan = dossier_inventory_store.claim(db, contest_id=contest)
            with db.transaction():
                before = dossier_inventory_store.current(db, scan)
                original = before[1]['acts'][0]
                update = evidence(19, signed='2026-07-02', stage='registration_open', refs=(original,))
                update['beneficiary'] = original['beneficiary']
                self.assertEqual(publish_act(db, update)['contest_id'], contest)
                self.assertFalse(dossier_inventory_store.fence(db, scan, before))
            count, = db.execute('''SELECT count(*) FROM public.dentro_iaia_dossier_inventory_manifest
                WHERE contest_id=%s''', (contest,)).fetchone()
            self.assertEqual(count, 0)

    def test_worker_persists_and_resumes_exact_page_two(self):
        with (psycopg.connect(DB, autocommit=True) as db, db.transaction(force_rollback=True),
              TemporaryDirectory() as artifacts):
            contest, article = self._publish(db, url=HOME,
                                             notice='Concurso público organizado pelo IBGP.')
            responses = _ibgp_responses('CONCURSO PÚBLICO DO INSTITUTO EXEMPLO - EDITAL Nº 17/2026')
            next_page = TAB + '?page=2'
            network = Network({**responses,
                               TAB: _json(TAB, [], link='<?page=2>; rel="next"'),
                               next_page: _json(next_page, [{'id': 3, 'nome': 'Anexo', 'nomeReal': 'anexo.pdf'}])})
            objects = _FixtureObjects()
            objects.retained[digest(article.raw)] = article.raw
            outcome = dossier_events.run_one(db, artifacts, objects, [], contest_id=contest, network=network)
            self.assertEqual(outcome['state'], 'event_resolved', outcome)
            for _ in range(3):
                progress = dossier_inventory.run_one(db, artifacts, objects, contest_id=contest, network=network)
                self.assertEqual(progress['state'], 'inventorying', progress)
            self.assertEqual(network.calls.count(TAB), 1)
            self.assertEqual(network.calls.count(next_page), 1)
            pages = db.execute('''SELECT page,receipt->>'next' FROM public.dentro_iaia_dossier_inventory_manifest
                WHERE contest_id=%s AND tab='editais' ORDER BY page''', (contest,)).fetchall()
            self.assertEqual(pages, [(1, next_page), (2, None)])
