"""Verify contest-scoped terminal observations and retained replay boundaries."""
from datetime import date, timedelta
import json
import os
from pathlib import Path
import tempfile
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.act_intake import _item, _publish_item
from rebuild.core.encoding import canonical, digest
from rebuild.listings import active_anchor_store
from rebuild.transport.http import Response, SourceFailure
from rebuild.transport.bodies import retain
from rebuild.listings.range_unimontes_active import (
    _terminal_register, replay_roster_item, replay_unimontes, roster_anchor, scan_unimontes,
)


DAY = date(2025, 6, 12)
STAMP = '2025-06-12T15:00:00+00:00'
ROOT_ID = 'mg-unimontes-active'
PROFILE = json.loads(Path(__file__).with_name('range_sources.json').read_bytes())['profiles'][ROOT_ID]
ROOT = PROFILE['institution_root']
PORTAL = 'https://concurso.unimontes.br'
INDEX, ARCHIVE, ACTIVE, CLOSED = ROOT + 'editais/', PORTAL + '/', PORTAL + '/abertas/', PORTAL + '/encerradas/'
WINDOW = '01/06/2025 a 30/06/2025'
DEPARTMENTS = {7: 'Departamento de Biologia', 8: 'Departamento de Artes', 9: 'Departamento de História'}
EMPTY = '<h1>Sem Atualizações até o momento</h1>'
ONGOING = PORTAL + '/andamento/'
TERMINAL = ('<table><tr><th>Edital</th><th>Departamento</th></tr>'
            '<tr><td>07/2025</td><td>Departamento de Biologia</td></tr></table>'
            '<ul><li><a href="/historia/">Departamento de História</a></li></ul>')


def _html(raw, url):
    return Response(url, raw.encode(), 200, {'content-type': 'text/html'})


def _terminal(raw):
    return _html('<main><h2>Concursos Encerrados</h2>' + raw + '</main>', CLOSED)


def _pdf_url(kind, serial):
    return f'{PORTAL}/wp-content/uploads/{kind}-{serial}.pdf'


def _official_pdf(serial, name, amended=False):
    institution = PROFILE['institution']
    caption = (f'2ª Retificação do Edital nº {serial:02}/2025. Estágio probatório; período de inscrições de {WINDOW}.'
               if amended else f'{institution["government_heading"]} Edital de Concurso Público da {institution["name"]} '
               f'- {institution["heading_alias"]} Nº {serial:02}/2025, de 4 de maio de 2025 {name} '
               f'{institution["permanent_declaration"]}')
    return f'%PDF-1.4\n{caption}\n%%EOF'.encode()


def _native_text(raw, _deadline):
    return [raw.decode().removeprefix('%PDF-1.4\n').removesuffix('\n%%EOF')]


class SourceFixture:
    def __init__(self, directory, terminal, registering=DEPARTMENTS):
        self.directory, self.receipts = directory, []
        roster = ('<table><tr><th>Edital</th><th>Departamento</th><th>Período de Inscrição</th>'
                  '<th>Inscrições em</th></tr>')
        archive = f'<a href="{ACTIVE}">Inscrições abertas</a><a href="{CLOSED}">Concursos encerrados</a>'
        self.pages = {ROOT: _html(f'<a href="{INDEX}">Editais</a>', ROOT),
                      INDEX: _html(f'<a href="{ARCHIVE}">Acesso - Editais</a>', INDEX), CLOSED: _terminal(terminal)}
        for serial, name in DEPARTMENTS.items():
            if serial in registering:
                roster += (f'<tr><td>{serial:02}/2025</td><td>{name}</td><td>{WINDOW}</td><td>'
                           f'<a href="https://{PROFILE["registration_host"]}/login?edital={serial:02}-2025">Link</a></td></tr>')
            for kind, caption in (('edital', f'Edital {serial} – {name} – Publicado em 5 de maio de 2025'),
                                  ('retificacao', f'2ª Retificação – Edital {serial} – Publicada em 20 de maio de 2025')):
                url = _pdf_url(kind, serial)
                self.pages[url] = Response(url, _official_pdf(serial, name, kind == 'retificacao'), 200,
                                           {'content-type': 'application/pdf'})
                archive += f'<a href="{url}">{caption}</a>'
        self.pages.update({ACTIVE: _html(roster + '</table>', ACTIVE), ARCHIVE: _html(archive, ARCHIVE)})

    def add_departments(self, serials):
        archive = self.pages[ARCHIVE].raw.decode() + f'<a href="{ONGOING}">Concursos em Andamento</a>'
        self.pages[ARCHIVE] = _html(archive, ARCHIVE)
        roster = '<h2>Concursos em Andamento</h2>'
        for serial in serials:
            department = DEPARTMENTS[serial]
            url = f'{PORTAL}/departamento-{serial}/'
            roster += f'<a href="{url}">{department}</a>'
            entry = f'Edital {serial} – {department} – Publicado em 5 de maio de 2025'
            self.pages[url] = _html(f'<h2>{department}</h2><a href="{_pdf_url("edital", serial)}">{entry}</a>', url)
        self.pages[ONGOING] = _html(roster, ONGOING)

    def add_amendment(self, serial, *, number=3, parent=None, published=12, signed=11, file_suffix='', faculty_masthead=False):
        department = DEPARTMENTS[serial]
        page = f'{PORTAL}/departamento-{serial}/'
        url = _pdf_url(f'amendment-{number}{file_suffix}', serial)
        caption = f'{number}ª Retificação – Edital {serial:02} – Publicada em {published} de junho de 2025'
        self.pages[page] = _html(self.pages[page].raw.decode() + f'<a href="{url}">{caption}</a>', page)
        institution = PROFILE['institution']
        name, alias = (institution[key] for key in ('name', 'heading_alias'))
        masthead = f'Edital de Concurso Público da {name} – {alias}'
        if faculty_masthead:
            masthead = (f'{name} – {alias}\nConcurso público de provas e títulos para provimento de\n'
                        'cargos da carreira de professor de educação superior')
        text = (f'{institution["government_heading"]} {masthead}'
                f' {department}\nEDITAL Nº {serial:02}/2025 – {number}ª RETIFICAÇÃO\n'
                f'O Reitor torna pública a {number}ª Retificação do Edital nº {parent or serial:02}/2025. '
                f'Reitoria da {name} – {alias}, em Montes Claros/MG, aos {signed} de junho de 2025.')
        self.pages[url] = Response(url, f'%PDF-1.4\n{text}\n%%EOF'.encode(), 200,
                                   {'content-type': 'application/pdf'})
        return url

    def __call__(self, url, *, parent=None, **_options):
        response = self.pages[url]
        self.receipts.append({'url': url, 'method': 'GET', 'status': 200, 'parent': parent, 'retrieved_at': STAMP,
                              'sha256': retain(self.directory, response.raw)})
        return response

    def scan(self, anchors=(), window=(DAY, DAY), *, amendment_version=2):
        result = scan_unimontes(ROOT, window, self, PROFILE, time.monotonic() + 5,
                                registration_only=ONGOING not in self.pages, anchors=anchors, amendment_version=amendment_version)
        return dict(result, root={'id': ROOT_ID}, root_url=ROOT, adapter='portal', window=[str(day) for day in window],
                    requests=self.receipts)

    def add_conflicting_capture(self, url):
        alternate = retain(self.directory, self.pages[url].raw + b'\n')
        original = next(row for row in self.receipts if row['url'] == url)
        self.receipts.append({**original, 'sha256': alternate})


class TerminalRosterTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch('rebuild.listings.range_unimontes_active._pdf_text', side_effect=_native_text))

    def test_confirmed_and_department_only_entries_scope_admissions(self):
        prior = SourceFixture(self.directory, EMPTY).scan()
        anchors = [roster_anchor(act) for act in prior['official_acts']]
        source = SourceFixture(self.directory, TERMINAL)
        result = source.scan(anchors)
        self.assertEqual([act['identity']['identifier'] for act in result['official_acts']], ['8/2025'])
        self.assertEqual([(row['identity']['identifier'], row['state']) for row in result['official_act_availability']],
                         [('7/2025', 'withheld'), ('8/2025', 'ongoing')])
        self.assertEqual({row.get('identifier'): row['reason'] for row in result['gaps']}, {
            None: 'dated_roster_terminal_entries_unresolved', '7/2025': 'dated_roster_terminal_entry_confirmed',
            '9/2025': 'dated_roster_terminal_entry_ambiguous',
        })
        self.assertNotIn(_pdf_url('edital', 7), {row['url'] for row in source.receipts})
        self.assertEqual(replay_unimontes(result, self.directory), result['official_acts'])
        self.assertEqual(replay_roster_item(result, self.directory, 0, availability=True),
                         result['official_act_availability'][0])

    def test_selected_registration_ignores_an_unrelated_ambiguous_pdf(self):
        source = SourceFixture(self.directory, EMPTY)
        result = source.scan()
        self.assertNotIn('terminal_contest_roster', {row['kind'] for row in result['archive_coverage']})
        self.assertEqual(replay_unimontes(result, self.directory), result['official_acts'])
        source.add_conflicting_capture(_pdf_url('retificacao', 8))
        self.assertEqual(replay_roster_item(result, self.directory, 0), result['official_acts'][0])
        self.assertEqual(replay_roster_item(result, self.directory, 0, availability=True),
                         result['official_act_availability'][0])
        for call in (lambda: replay_roster_item(result, self.directory, 1),
                     lambda: replay_unimontes(result, self.directory)):
            with self.assertRaisesRegex(SourceFailure, 'court_replay_evidence_ambiguous'):
                call()
        source.add_conflicting_capture(CLOSED)
        with self.assertRaisesRegex(SourceFailure, 'court_replay_evidence_ambiguous'):
            replay_roster_item(result, self.directory, 0)

    def test_ongoing_departments_are_scoped_and_replayed_separately(self):
        source = SourceFixture(self.directory, TERMINAL, registering=())
        source.add_departments([7, 8, 9])
        result = source.scan()
        self.assertEqual([act['identity']['identifier'] for act in result['official_acts']], ['8/2025'])
        self.assertEqual(replay_unimontes(result, self.directory), result['official_acts'])
        source.add_conflicting_capture(PORTAL + '/departamento-9/')
        self.assertEqual(replay_roster_item(result, self.directory, 0), result['official_acts'][0])

    def test_dated_amendment_replays_the_exact_parent_and_document(self):
        source = SourceFixture(self.directory, EMPTY, registering=())
        source.add_departments([7, 8])
        url = source.add_amendment(7)
        unrelated = source.add_amendment(8, number=4)
        result = source.scan()
        first, second, amendment, _ = result['official_acts']
        self.assertEqual([row['identity'] for row in result['official_act_availability']],
                         [first['identity'], second['identity']])
        self.assertEqual(amendment['identity'], {
            **first['identity'], 'kind': 'retificacao', 'identifier': '7/2025 - 3ª retificação',
            'signed_on': '2025-06-11'})
        self.assertEqual(amendment['published_on'], '2025-06-12')
        self.assertIsNone(amendment['lifecycle'])
        self.assertEqual(amendment['references'], [first['identity']])
        self.assertEqual(amendment['facts'].keys(), {'department_index_url'})
        self.assertEqual(amendment['source']['url'], url)
        self.assertEqual(replay_unimontes(result, self.directory), result['official_acts'])
        self.assertEqual(_item(result, digest(canonical(result)), 2, self.directory), ('act', amendment))
        source.add_conflicting_capture(unrelated)
        self.assertEqual(replay_roster_item(result, self.directory, 2), amendment)
        source.add_conflicting_capture(url)
        self.assertEqual(replay_roster_item(result, self.directory, 0), first)
        with self.assertRaisesRegex(SourceFailure, 'court_replay_evidence_ambiguous'):
            replay_roster_item(result, self.directory, 2)

    def test_amendments_require_matching_parent_date_and_unambiguous_row(self):
        source = SourceFixture(self.directory, EMPTY, registering=())
        source.add_departments([7, 8, 9])
        source.add_amendment(7, parent=8)
        source.add_amendment(8)
        source.add_amendment(8, file_suffix='-duplicate')
        source.add_amendment(9, signed=13)
        result = source.scan()
        self.assertEqual([act['identity']['kind'] for act in result['official_acts']], ['edital'] * 3)
        self.assertEqual({gap['reason'] for gap in result['gaps']}, {
            'ongoing_department_amendment_identity_unverified',
            'ongoing_department_amendment_row_ambiguous',
            'ongoing_department_amendment_chronology_unverified',
        })

    def test_alternate_masthead_keeps_parent_checks_and_old_receipts(self):
        source = SourceFixture(self.directory, EMPTY, registering=())
        source.add_departments([7, 8])
        url = source.add_amendment(7, faculty_masthead=True)
        wrong_parent = source.add_amendment(8, parent=7, faculty_masthead=True)

        old = source.scan(amendment_version=1)
        self.assertEqual(replay_unimontes(old, self.directory), old['official_acts'])
        self.assertEqual(len(old['official_acts']), 2)
        source.receipts = []

        current = source.scan()
        self.assertEqual(len(current['official_acts']), 3)
        self.assertEqual(current['official_acts'][2]['source']['url'], url)
        self.assertEqual(replay_roster_item(current, self.directory, 2), current['official_acts'][2])
        self.assertIn({'url': wrong_parent, 'reason': 'ongoing_department_amendment_identity_unverified'},
                      current['gaps'])

    def test_amendment_uses_requested_window_and_preserves_legacy_receipts(self):
        source = SourceFixture(self.directory, EMPTY, registering=())
        source.add_departments([7])
        url = source.add_amendment(7)
        older = DAY - timedelta(days=1)
        result = source.scan(window=(older, older))
        self.assertEqual(len(result['official_acts']), 1)
        self.assertNotIn(url, {row['url'] for row in source.receipts})
        source.receipts.clear()
        result = source.scan()
        result.pop('department_amendments_version')
        result['official_acts'].pop()
        self.assertEqual(replay_unimontes(result, self.directory), result['official_acts'])
        self.assertEqual(replay_roster_item(result, self.directory, 0), result['official_acts'][0])

    def test_terminal_observation_survives_an_unreadable_active_roster(self):
        anchors = [roster_anchor(act) for act in SourceFixture(self.directory, EMPTY).scan()['official_acts']]
        source = SourceFixture(self.directory, TERMINAL)
        source.pages[ACTIVE] = _html('<p>Atualizações pendentes.</p>', ACTIVE)
        result = source.scan(anchors)
        self.assertEqual(result['official_acts'], [])
        self.assertEqual(result['gaps'][-1]['reason'], 'dated_roster_active_roster_unverified')
        self.assertEqual(replay_roster_item(result, self.directory, 0, availability=True),
                         result['official_act_availability'][0])

    def test_unknown_conflicting_and_paginated_terminal_layouts_fail(self):
        for raw in ('<ul><li>Resultados antigos</li></ul>', TERMINAL + '<li>Resultado sem referência</li>',
                    TERMINAL + '<a rel="next" href="/page/2/">Próxima página</a>',
                    '<p>Edital 7/2025 e 9/2025</p>', EMPTY + TERMINAL, '<table><tr><td></td></tr></table>'):
            with self.subTest(raw=raw), self.assertRaisesRegex(SourceFailure, 'terminal_register_unqualified'):
                _terminal_register(_terminal(raw))


@skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class TerminalAnchorStoreTests(TestCase):
    def test_amendment_reuses_parent_without_remembering_an_opening_or_resetting_findings(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch('rebuild.listings.range_unimontes_active._pdf_text', side_effect=_native_text))
        connection = self.enterContext(psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True))
        self.enterContext(connection.transaction(force_rollback=True))
        source = SourceFixture(directory, EMPTY, registering=())
        source.add_departments([7])
        source.add_amendment(7, faculty_masthead=True)
        result = source.scan()
        opening, amendment = result['official_acts']
        first = publish_act(connection, {**opening, 'facts': {
            **opening['facts'], 'it_status': 'eligible', 'workplace_ufs': ['31']}})
        kind, item = _item(result, digest(canonical(result)), 1, directory)
        key = (uuid4().hex * 2, ROOT_ID, DAY, 1, 1)
        outcome = _publish_item(connection, key, result, kind, item)
        self.assertEqual((outcome['status'], outcome['contest_id'], outcome['revision']),
                         ('queued', first['contest_id'], 2))
        snapshot, = connection.execute('''SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
            WHERE contest_id=%s AND revision=2''', (first['contest_id'],)).fetchone()
        self.assertEqual(snapshot['acts'][1], amendment)
        self.assertEqual((snapshot['lifecycle'], snapshot['it_status'], snapshot['workplace_ufs']),
                         ('edital_published', 'eligible', ['31']))
        self.assertEqual(_publish_item(connection, key, result, kind, item)['status'], 'replayed')
        self.assertEqual(connection.execute('''SELECT count(*) FROM public.dentro_iaia_active_source_anchor
            WHERE run_id=%s''', (key[0],)).fetchone(), (0,))

    def test_terminal_status_queues_only_the_exact_previously_published_contest(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch('rebuild.listings.range_unimontes_active._pdf_text', side_effect=_native_text))
        connection = self.enterContext(psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True))
        self.enterContext(connection.transaction(force_rollback=True))
        prior = SourceFixture(directory, EMPTY).scan()
        old_run = uuid4().hex * 2
        connection.execute('''INSERT INTO public.dentro_iaia_date_range_checkpoint
            (run_id,root_id,publication_day,attempt,input_digest,receipt_digest,payload)
            VALUES (%s,%s,%s,1,%s,%s,%s)''', (old_run, ROOT_ID, DAY, 'a' * 64, digest(canonical(prior)), Jsonb(prior)))
        published = [publish_act(connection, act) for act in prior['official_acts']]
        connection.execute('''INSERT INTO public.dentro_iaia_official_act_intake
            (run_id,root_id,publication_day,attempt,ordinal,state)
            SELECT %s,%s,%s,1,n,'delivered_to_outbox' FROM generate_series(0,%s) n''',
                           (old_run, ROOT_ID, DAY, len(published) - 1))

        anchors, deferred = active_anchor_store.observed_batch(connection, ROOT_ID, DAY, roster=True)
        self.assertEqual((len(anchors), deferred), (3, 0))
        result = SourceFixture(directory, TERMINAL).scan(anchors)
        ordinal = len(result['official_acts'])
        kind, hold = _item(result, digest(canonical(result)), ordinal, directory)
        outcome = _publish_item(connection, (uuid4().hex * 2, ROOT_ID, DAY, 1, ordinal), result, kind, hold)
        self.assertEqual((outcome['status'], outcome['contest_id']), ('queued', published[0]['contest_id']))
        rows = connection.execute('''SELECT contest_id::text,envelope->'payload'->'observation'->>'state'
            FROM public.dentro_iaia_official_availability_outbox WHERE contest_id::text=ANY(%s)''',
                                  ([item['contest_id'] for item in published],)).fetchall()
        self.assertEqual(rows, [(published[0]['contest_id'], 'withheld')])
