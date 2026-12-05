"""Verify event selection, narrow referrals, and generation-bound receipts."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

import psycopg

from rebuild.catalog.act_delivery import publish_act
from rebuild.events.test_act_snapshots import evidence
from rebuild.core.encoding import canonical, digest
from rebuild.listings import dossier_queue
from rebuild.listings.dossier_event_authority import current, linked_appointment
from rebuild.listings.dossier_event_discovery import EventFetch, resolve
from rebuild.listings.dossier_event_identity import opening
from rebuild.listings.dossier_events import finish, read_directories, run_one
from rebuild.transport.http import Response
from rebuild.listings.range_trt10_organizer import API, SCRIPT_MARKERS


GAZETTE = 'https://www.in.gov.br/web/dou/-/edital-instituto-exemplo-123'
ROOT = 'https://autarquia.gov.br/selecoes/'
HOST = 'https://www.cebraspe.org.br'
EVENT = HOST + '/concursos/IE_EVENT'
SCRIPT = HOST + '/concursos/static/js/main.01234567.chunk.js'
NOTICE = 'Concurso Público executado pelo Cebraspe.'
TITLE = 'Instituto Exemplo - IE'
DB = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')


def html(url, text):
    return Response(url, text.encode(), 200, {'content-type': 'text/html'})


def event_rows(slug='IE_EVENT', *, identifier=2, titles=('Edital nº 17 - Abertura',),
               role='Analista de Dados', issuer='IE 26 DADOS'):
    url = HOST + '/concursos/' + slug
    endpoint = API + '/' + slug
    body = {'eventoURL': slug, 'eventoTipo': 'concursos', 'eventoAno': 2026, 'idEvento': identifier,
            'eventoNomeCompleto': issuer, 'eventoCargos': [{'area': f'Cargo 1: {role} - Especialidade: Geral'}],
            'arquivosEdital': [{'descricaoArquivo': title} for title in titles]}
    return {url: html(url, f'<script src="{SCRIPT.removeprefix(HOST)}"></script>'),
            SCRIPT: Response(SCRIPT, '\n'.join(SCRIPT_MARKERS).encode(), 200,
                             {'content-type': 'application/javascript'}),
            endpoint: Response(endpoint, canonical(body), 200, {'content-type': 'application/json'})}


class Network:
    """Replay exact HTTP responses at the I/O boundary."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, url, method, body, headers, allowance, deadline):
        self.calls.append(url)
        return self.responses[url]


def source(url, text, hrefs=()):
    return {'url': url, 'sha256': digest(text.encode()), 'text': text, 'hrefs': hrefs}


class DossierEventTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.expected = opening(TITLE, '0017/2026', '2026-07-01', GAZETTE, role='Analista de Dados')

    def _visit(self, responses, source_entry, **options):
        network = Network(responses)
        fetch = EventFetch(source_entry['url'], self.directory, time.monotonic() + 10, network=network)
        if appointment := options.get('appointment'):
            fetch.grant(appointment['url'])
            fetch(appointment['url'], parent=source_entry['url'])
        return resolve(self.expected, source_entry, fetch, **options), network.calls

    def test_relative_href_and_same_event_redirect_keep_provenance(self):
        start = HOST + '/concursos/IE_EVENT/'
        qualifier = HOST + '/diario'
        responses = {**event_rows(), start: Response(start, b'', 302, {'location': '../IE_EVENT'})}
        proof, calls = self._visit(responses, source(qualifier, NOTICE + ' ' + EVENT, ('concursos/IE_EVENT/',)))
        self.assertEqual(proof['event']['id'], 2)
        self.assertEqual(proof['referrals'][1]['literal'], 'concursos/IE_EVENT/')
        # An equivalent presentation was only visited once.
        self.assertEqual(calls.count(API + '/IE_EVENT'), 1)
        proof, calls = self._visit(responses, source(qualifier, NOTICE, ('concursos/IE_EVENT/',)))
        self.assertEqual(calls[:2], [start, EVENT])
        self.assertEqual([r['status'] for r in proof['receipts'][:2]], [302, 200])
        self.assertEqual(proof['receipts'][1]['parent'], start)

    def test_wrong_event_same_banca_and_same_issuer_wrong_career_are_pending(self):
        for rows, reason in [(event_rows(issuer='Outro Órgão'), 'organizer_event_issuer_or_year_mismatch'),
                             (event_rows(role='Técnico Administrativo'), 'organizer_event_career_identity_unverified'),
                             (event_rows(titles=('Edital nº 18 - Abertura',)), 'organizer_event_edital_mismatch')]:
            proof, _ = self._visit(rows, source(GAZETTE, NOTICE + ' ' + EVENT))
            self.assertEqual((proof['state'], proof['issue']), ('pending', reason))

    def test_competing_edital_labels_and_competing_event_ids_are_pending(self):
        conflicting = event_rows(titles=('Edital nº 17 - Abertura', 'Edital nº 18 - Abertura'))
        proof, _ = self._visit(conflicting, source(GAZETTE, NOTICE + ' ' + EVENT))
        self.assertEqual(proof['issue'], 'organizer_event_edital_mismatch')
        both = {**event_rows(), **event_rows('IE_OTHER', identifier=5)}
        proof, _ = self._visit(both, source(GAZETTE, NOTICE, (EVENT, HOST + '/concursos/IE_OTHER')))
        self.assertEqual(proof['issue'], 'organizer_event_ambiguous')

    def test_cross_scope_redirect_stops_before_unapproved_request(self):
        target = 'https://outside.example/concursos/IE_EVENT'
        rows = {EVENT: Response(EVENT, b'', 302, {'location': target})}
        proof, calls = self._visit(rows, source(GAZETTE, NOTICE, (EVENT,)))
        self.assertEqual(proof['issue'], 'event_route_outside_qualified_scope')
        self.assertEqual(calls, [EVENT])

    def test_redirect_to_another_event_on_the_same_banca_is_denied(self):
        target = HOST + '/concursos/IE_OTHER'
        rows = {EVENT: Response(EVENT, b'', 302, {'location': target})}
        proof, calls = self._visit(rows, source(GAZETTE, NOTICE, (EVENT,)))
        self.assertEqual(proof['issue'], 'organizer_redirect_changes_event')
        self.assertEqual(calls, [EVENT])

    def test_directory_requires_banca_and_exact_gazette_backlink_in_same_row(self):
        exact = f'<p><a href="{GAZETTE}">Edital n° 17</a>{{}}</p>'
        good = f'<a href="{EVENT}">Banca Cebraspe</a>'
        wrong = f'<p><a href="https://www.in.gov.br/web/dou/-/edital-999">Outro edital</a><a href="{HOST}/concursos/IE_OTHER">Cebraspe</a></p>'
        directories = [{'issuer': TITLE, 'root': ROOT, 'scope': ROOT}]
        for linked in (False, True):
            page = html(ROOT, exact.format(good if linked else '') + wrong)
            proof, calls = self._visit({ROOT: page, **event_rows()}, source(GAZETTE, 'Sem endereço eletrônico'),
                                       directories=directories)
            self.assertEqual(proof['state'], 'resolved' if linked else 'pending')
            self.assertNotIn(HOST + '/concursos/IE_OTHER', calls)

    def test_qualified_js_directory_uses_exact_browser_grants(self):
        from backend.collectors.browser_client import RenderedBody

        script = ROOT + 'list.js'
        shell = html(ROOT, '<html><script src="list.js"></script><div id="app"></div></html>')
        body = f'<p><a href="{GAZETTE}">Edital</a><a href="{EVENT}">Banca</a></p>'.encode()
        rendered = RenderedBody(body, {'sha256': digest(body)})
        directories = [{'issuer': TITLE, 'root': ROOT, 'scope': ROOT, 'browser_exact': [script]}]
        with patch('backend.collectors.browser_client.render_application_shell', return_value=rendered) as browser:
            proof, _ = self._visit({ROOT: shell, **event_rows()}, source(GAZETTE, 'Consulta oficial'),
                                   directories=directories)
        self.assertEqual(proof['event']['id'], 2)
        self.assertEqual(browser.call_args.args[-1], {'roots': [], 'exact': [ROOT, script]})
        self.assertEqual(proof['receipts'][1]['sha256'], digest(body))

    def test_shipped_self_run_portal_holds_before_its_reader_without_a_request(self):
        entries = read_directories(Path(__file__).with_name('dossier_event_directories.json'))
        self.assertEqual([entry['reader'] for entry in entries], ['unimontes', 'ifmg'])
        for entry in entries:
            portal = {**entry, 'issuer': TITLE}
            proof, calls = self._visit({}, source(GAZETTE, 'Sem banca', (portal['root'],)), directories=[portal])
            self.assertEqual((proof['state'], proof['issue']), ('pending', 'institution_reader_pending'))
            self.assertEqual(calls, [])

    def test_directory_reader_must_be_known(self):
        path = self.directory / 'directories.json'
        path.write_text('{"directories": [{"issuer": "IE", "root": "%s", "scope": "%s", "reader": "site"}]}'
                        % (ROOT, ROOT))
        with self.assertRaisesRegex(ValueError, 'Invalid institution directory entry'):
            read_directories(path)

    def test_later_appointed_banca_needs_explicit_act_relationship(self):
        act = evidence(uuid4().hex, stage='edital_published')
        unrelated = evidence(uuid4().hex, signed='2026-07-02', stage='banca_selected')
        appointed = evidence(uuid4().hex, signed='2026-07-03', stage='banca_selected', refs=(act,))
        snapshot = {'acts': [act, unrelated, appointed]}
        self.assertEqual(linked_appointment(snapshot, act), appointed)
        later = {**source(appointed['source']['url'], NOTICE + ' ' + EVENT), 'act_key': appointed['identity']}
        proof, _ = self._visit({later['url']: html(later['url'], later['text']), **event_rows()},
                               source(GAZETTE, 'Sem banca indicada'), appointment=later)
        self.assertEqual(proof['event']['id'], 2)
        self.assertEqual(proof['appointment']['act_key'], appointed['identity'])


@skipUnless(DB, 'Isolated migrated iaia database required')
class DossierEventPersistenceTests(TestCase):
    def test_act_only_approval_resolves_and_persists_exact_generation(self):
        with psycopg.connect(DB, autocommit=True) as connection, connection.transaction(force_rollback=True):
            act = evidence(17, stage='edital_published')
            act['identity']['kind'] = 'edital'
            act['beneficiary']['name'] = 'Instituto Exemplo'
            body = html(GAZETTE, '<article id="materia"><div class="detalhes-dou">Publicado em: 01/07/2026 | '
                        'Edição: 1 | Seção: 3 | Página: 1 Órgão: Instituto Exemplo</div>'
                        f'<div class="texto-dou">{NOTICE} <a href="{EVENT}">Banca</a></div>'
                        '<div class="informacao-conteudo-dou">Este conteúdo não substitui o publicado na versão '
                        'certificada.</div><a id="versao-certificada" href="/pagina">Original</a></article>')
            act['source'].update(url=GAZETTE, document_digest=digest(body.raw))
            result = publish_act(connection, act)
            contest_id = result['contest_id']
            network = Network({GAZETTE: body, **event_rows(issuer='Instituto Exemplo')})
            with TemporaryDirectory() as artifacts:
                outcome = run_one(connection, artifacts, None, [], contest_id=contest_id, network=network)
                self.assertEqual(outcome['state'], 'event_resolved')
                self.assertEqual(run_one(connection, artifacts, None, [], contest_id=contest_id), {'state': 'idle'})
            proof, checksum = connection.execute('''SELECT proof,proof_digest
                FROM public.dentro_iaia_dossier_event_resolution WHERE contest_id=%s AND generation=1 AND attempt=1''',
                (contest_id,)).fetchone()
            self.assertEqual(checksum, digest(canonical(proof)))
            self.assertEqual(proof['event']['id'], 2)
            self.assertEqual(proof['authority']['act_revision'], 1)
            self.assertEqual(connection.execute('''SELECT count(*) FROM public.dentro_iaia_dossier_inventory_origin
                WHERE contest_id=%s''', (contest_id,)).fetchone(), (0,))

    def test_authorization_without_opening_persists_pending_reason(self):
        with psycopg.connect(DB, autocommit=True) as connection, connection.transaction(force_rollback=True):
            outcome = publish_act(connection, evidence(uuid4().hex))
            with TemporaryDirectory() as artifacts:
                result = run_one(connection, artifacts, None, [], contest_id=outcome['contest_id'])
            proof, = connection.execute('''SELECT proof FROM public.dentro_iaia_dossier_event_resolution
                WHERE contest_id=%s AND generation=1 AND attempt=1''', (outcome['contest_id'],)).fetchone()
            self.assertEqual((result['state'], proof['issue']), ('pending', 'official_opening_pending'))

    def test_new_approved_act_fences_stale_event_proof(self):
        with psycopg.connect(DB, autocommit=True) as connection, connection.transaction(force_rollback=True):
            authorization = evidence(uuid4().hex)
            contest_id = publish_act(connection, authorization)['contest_id']
            stale = dossier_queue.claim(connection, contest_id=contest_id)
            original = current(connection, stale)
            notice = evidence(17, signed='2026-07-02', stage='edital_published', refs=(authorization,))
            notice['identity']['kind'] = 'edital'
            self.assertEqual(publish_act(connection, notice)['contest_id'], contest_id)
            self.assertEqual(finish(connection, stale, original, {'state': 'resolved', 'event': {'id': 2}}), 'held')
            self.assertEqual(connection.execute('''SELECT count(*) FROM public.dentro_iaia_dossier_event_resolution
                WHERE contest_id=%s''', (contest_id,)).fetchone(), (0,))
