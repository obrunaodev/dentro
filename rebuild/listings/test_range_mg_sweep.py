"""Verify official gallery scope, publisher pagination and bounded PostgreSQL resume."""
from datetime import date
from html import escape
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from rebuild.listings.date_range import roots_and_profiles
from rebuild.listings.range_store import previous
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response, SourceFailure
from rebuild.transport.bodies import retain
from rebuild.listings.range_mg_gallery import CATEGORY, read_gallery
from rebuild.listings.range_mg_sweep import ROOT_ID, _GalleryFetch, advance, verify_gallery_receipt
from rebuild.institutions.sync import connect


SCOPE = 'https://www.mg.gov.br/planejamento'
ARCHIVE = SCOPE + '/pagina/concursos'
SEARCH = SCOPE + '/busca-documentos'
BASE_FIELDS = {'texto': '', CATEGORY: '42', 'field_tags_tid': 'Edital Regional', 'data_filter[min]': '',
               'data_filter[max]': ''}


def url(*, page=None, category_field=CATEGORY, **fields):
    parameters = {**BASE_FIELDS, **fields}
    parameters[category_field] = parameters.pop(CATEGORY)
    if page is not None:
        parameters['page'] = page
    return SEARCH + '?' + urlencode(parameters)


def _form_html(location):
    fields = parse_qs(urlsplit(location).query, keep_blank_values=True)
    category = fields.get(CATEGORY, fields.get(CATEGORY + '[0]', ['All']))[0]
    inputs = ''.join(f'<input name="{name}" value="{escape(fields.get(name, [""])[0])}">'
                     for name in BASE_FIELDS if name != CATEGORY)
    return (f'<form method="get" action="{urlsplit(SEARCH).path}">{inputs}'
            f'<select name="{CATEGORY}"><option selected value="{category}"></option></select></form>')


def _row(name):
    return ('<div class="views-row"><div class="views-field-name">'
            f'<a hreflang="pt-br" href="{SCOPE}/documento/{name}">{name}</a></div></div>')


def _html(location, name, *, position=None, links=()):
    if position is None:
        pager = ''
    else:
        anchors = ''.join(f'<li><a {attrs} href="{escape(target)}">{label}</a></li>'
                          for target, label, attrs in links)
        pager = f'<nav><ul class="js-pager__items"><li class="active"><span>{position}</span></li>{anchors}</ul></nav>'
    return (_form_html(location) + '<div class="view-id-documentos_domain">'
            + _row(name) + pager + '</div>').encode()


def _history(second_document='later'):
    first, later = url(), url(page=1, category_field=CATEGORY + '[0]')
    pages = {
        first: _html(first, 'edital', position=1, links=[(later, '2', ''), (later, 'Seguinte', 'rel="next"'),
                                                        (later, 'Última', 'title="Ir para a última página"')]),
        later: _html(later, second_document, position=2, links=[(first, '1', '')]),
    }
    return first, later, pages


class GalleryPaginationTests(TestCase):
    def test_reads_pager_target_once_and_preserves_first_page_evidence(self):
        first, later, pages = _history()
        calls = []

        def fetch(target, *, parent):
            calls.append((target, parent))
            return Response(target, pages[target], 200, {})

        result = read_gallery(fetch, first, SCOPE, ARCHIVE, None)
        self.assertEqual(calls, [(first, ARCHIVE), (later, first)])
        self.assertEqual([page['page'] for page in result['pages']], [0, 1])
        self.assertEqual([row['title'] for row in result['attachments']], ['edital', 'later'])
        self.assertEqual(result['gaps'], [])

    def test_rejects_wrong_filter_or_missing_next_before_making_a_request(self):
        first = url()
        later = url(page=1, field_tags_tid='Different filter')
        for links, reason in (
                ([(later, '2', ''), (later, 'Próxima', 'rel="next"')], 'active_mg_gallery_pagination_scope_changed'),
                ([(url(page=1), '2', '')], 'active_mg_gallery_pagination_unverified')):
            with self.subTest(links=links):
                def fetch(target, *, parent):
                    self.assertEqual((target, parent), (first, ARCHIVE))
                    return Response(first, _html(first, 'edital', position=1, links=links), 200, {})

                result = read_gallery(fetch, first, SCOPE, ARCHIVE, None)
                self.assertEqual(result['gaps'], [{'url': first, 'reason': reason}])

    def test_rejects_duplicate_documents_and_ignores_incorrect_active_page(self):
        first, later, pages = _history('edital')
        for body, reason in (
                (pages[later], 'active_mg_gallery_empty_or_duplicate_documents'),
                (_html(later, 'later', position=1, links=[(first, '1', '')]), 'active_mg_gallery_current_page_mismatch')):
            with self.subTest(reason=reason):
                def fetch(target, *, parent):
                    return Response(target, pages[first] if target == first else body, 200, {})

                result = read_gallery(fetch, first, SCOPE, ARCHIVE, None)
                self.assertEqual(result['gaps'], [{'url': later, 'reason': reason}])
                self.assertEqual([row['title'] for row in result['attachments']], ['edital'])

    def test_rejects_wrong_official_filter_echo(self):
        first = url()

        def fetch(target, *, parent):
            return Response(first, _html(url(field_tags_tid='Different'), 'edital'), 200, {})

        result = read_gallery(fetch, first, SCOPE, ARCHIVE, None)
        self.assertEqual(result['gaps'][0]['reason'], 'active_mg_gallery_selected_filters_mismatch')

    def test_replays_retained_gallery_in_shared_body_directory(self):
        first = url()
        raw = _html(first, 'edital')
        with TemporaryDirectory() as folder:
            work = Path(folder)
            shared = work / 'shared'
            shared.mkdir()
            bodies = work / 'bodies'
            bodies.symlink_to(shared, target_is_directory=True)
            receipt = {'url': first, 'parent': ARCHIVE, 'method': 'GET', 'status': 200,
                       'sha256': retain(shared, raw), 'bytes': len(raw)}
            official = OfficialFetch(ARCHIVE, {'hosts': ['www.mg.gov.br']}, bodies, time.monotonic())
            fetch = _GalleryFetch(official, bodies, [receipt], ARCHIVE, None)
            result = read_gallery(fetch, first, SCOPE, ARCHIVE, None)
        self.assertEqual([row['title'] for row in result['attachments']], ['edital'])
        self.assertEqual(result['gaps'], [])
        self.assertEqual(official.receipts, [receipt])


@skipUnless(os.environ.get('DATABASE_DSN'), 'Set the isolated iaia PostgreSQL test DSN')
class GallerySweepPostgresTests(TestCase):
    def test_three_slices_replay_roster_and_successful_pages_before_retrying_failed_page(self):
        here = Path(__file__).parent
        root, = roots_and_profiles(here / 'pilot_sources.json', here / 'range_sources.json', [ROOT_ID])
        _, directory, profile = root
        member = 'https://www.mg.gov.br/instituicao_unidade/seplag'
        legacy = 'https://www.planejamento.mg.gov.br/'
        first, later, pages = _history()
        second = url(field_tags_tid='Another')
        offers = f'<a href="{escape(first)}">Edital Regional nº 01/2026</a>'
        offers += f'<a href="{escape(second)}">Edital Regional nº 02/2025</a>'
        publisher = {
            directory: ('<div class="view-id-estrutura_do_governo"><div class="title-estrutura-governamental">'
                        f'<a href="{member}">{profile["institution_directory"]["member_label"]}</a></div></div>').encode(),
            member: f'<div class="field--name-field-pagina-na-internet"><a href="{legacy}">Site</a></div>'.encode(),
            SCOPE: f'<a href="{ARCHIVE}">Concursos Públicos</a>'.encode(), ARCHIVE: offers.encode(),
            second: _html(second, 'anexo'), **pages,
        }
        calls = []

        def network(target, method, body, headers, limit, deadline, **options):
            calls.append(target)
            if target == legacy:
                return Response(legacy, b'', 301, {'location': SCOPE})
            if target == later and calls.count(later) == 1:
                raise SourceFailure('transport_TimeoutError')
            return Response(target, publisher[target], 200, {})

        def official(*args, **kwargs):
            return OfficialFetch(*args, network=network, **kwargs)

        window = (date(2026, 11, 9), date(2026, 11, 17))
        with TemporaryDirectory() as folder, connect() as connection, patch(
                'rebuild.listings.range_mg_sweep.OfficialFetch', official):
            def capture():
                return advance(connection, root, window, Path(folder), uuid, max_tasks=1, seconds=30)

            uuid = 'mg-sweep-test-' + uuid4().hex
            first_slice = capture()
            self.assertEqual(first_slice['states'], {'partial': 1, 'pending': 1})
            self.assertEqual(capture()['states'], {'checked': 1, 'pending': 1})
            self.assertEqual(capture()['states'], {'checked': 2})
            repeat = capture()
            self.assertEqual((repeat['state'], repeat['new_checkpoints']), ('complete', 0))
            roster = previous(connection, repeat['roster_run_id'], ROOT_ID, window[0])
            for line in (Path(folder) / repeat['gallery_checkpoint_file']).read_text().splitlines():
                result = json.loads(line)['result']
                gallery = verify_gallery_receipt(result, Path(folder) / 'bodies', root=root, roster_checkpoint=roster)
                self.assertEqual(gallery['current_activity'], 'unverified')
                expected = ['edital'] if gallery['url'] == first else []
                self.assertEqual([row['title'] for row in result['publications']], expected)
                result['gallery']['attachments'][0]['pdf_urls'].append('https://unverified.example/source.pdf')
                with self.assertRaisesRegex(SourceFailure, 'active_mg_gallery_replay_material_mismatch'):
                    verify_gallery_receipt(result, Path(folder) / 'bodies', root=root, roster_checkpoint=roster)
        self.assertEqual(calls, [directory, member, legacy, SCOPE, ARCHIVE, first, later, later, second])
