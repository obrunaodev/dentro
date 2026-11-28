"""Verify first-party prior-edital discovery and retained replay."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch

from rebuild.core.encoding import digest
from rebuild.listings.range_dou_authorizations import _collect_historical_results
from rebuild.transport.http import Response, SourceFailure
from rebuild.transport.bodies import retain
from rebuild.listings.range_prior_edital import _ROSTER, classify_prior_history, replay_prior_history


EMPLOYER = 'Instituto Federal de Pesquisa Costeira'
HOME = 'https://www.gov.br/pesquisa-costeira/pt-br'
ARCHIVE = HOME + '/concursos'
EVENT = ARCHIVE + '/concurso-2022'
PDF = EVENT + '/edital.pdf'
AUTH = 'https://www.in.gov.br/web/dou/-/portaria-costeira'
CAREER = 'Analista de Sistemas'
PAGES = [f'''{EMPLOYER}
EDITAL Nº 1, DE 3 DE ABRIL DE 2022
Concurso público para provimento de cargos
2 DOS CARGOS
2.1 CARGO 1: {CAREER}
Lotação: Brasília - DF
3 DAS INSCRIÇÕES
''']


class PriorEditalTests(TestCase):
    def setUp(self):
        storage = TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.storage = Path(storage.name).resolve()
        self.proofs = []
        self.act = {'beneficiary': {'name': EMPLOYER, 'institution_id': 'research'},
                    'lifecycle': 'authorized', 'published_on': '2026-07-01',
                    'source': {'url': AUTH, 'document_digest': 'a' * 64},
                    'facts': {'authorized_roles': [{'title': CAREER, 'vacancies': 2}], 'workplace_ufs': ['53']}}
        self.routes = {
            (_ROSTER, AUTH): f'<div id="parent-fieldname-text"><h3><a href="{HOME}">{EMPLOYER}</a></h3></div>',
            (HOME, _ROSTER): f'<a href="{ARCHIVE}">Concursos públicos</a>',
            (ARCHIVE, HOME): f'<a href="{EVENT}">Concurso público 2022</a>',
            (EVENT, ARCHIVE): f'<a href="{PDF}">Edital de Abertura</a>',
            (PDF, EVENT): '%PDF-prior-edital-with-retained-bytes',
        }

    def acquire(self, url, *, parent, limit):
        self.assertIn((url, parent), self.routes)
        raw = self.routes[url, parent].encode()
        self.proofs.append({'url': url, 'parent': parent, 'status': 200, 'method': 'GET',
                            'sha256': retain(self.storage, raw)})
        return Response(url, raw, 200, {'content-type': 'application/pdf' if url == PDF else 'text/html'})

    def test_unfamiliar_employer_exact_role_and_replay(self):
        with patch('rebuild.listings.range_prior_edital._pdf_text', return_value=PAGES) as extract:
            rows = classify_prior_history(self.acquire, self.act, [CAREER], time.monotonic() + 10)
            self.assertEqual(replay_prior_history(self.proofs, self.storage, self.act, [CAREER], time.monotonic() + 10), rows)
            self.assertEqual(extract.call_count, 2)
        self.assertEqual(len(rows), 1)
        self.assertEqual({k: rows[0][k] for k in ('role_title', 'source_url', 'exam_year')},
                         {'role_title': CAREER, 'source_url': PDF, 'exam_year': 2022})
        self.assertEqual(rows[0]['document_digest'], digest(self.routes[PDF, EVENT].encode()))
        self.assertNotIn('it_status', self.act['facts'])

    def test_exact_career_and_scoped_workplace(self):
        cases = ((PAGES, ['Analista Administrativo'], []),
                 ([PAGES[0].replace('Brasília - DF', 'Belo Horizonte - MG')], [CAREER], []),
                 ([PAGES[0].replace('Brasília - DF', 'a definir')], [CAREER], []),
                 ([PAGES[0].replace(CAREER, 'Analista Administrativo - Área: ciência de dados')],
                  ['Analista Administrativo'], ['Analista Administrativo — ciência de dados']),
                 ([PAGES[0].replace(CAREER, 'Analista Administrativo - Área: ciência de dados - direito')],
                  ['Analista Administrativo'], []))
        for pages, careers, expected in cases:
            with self.subTest(careers=careers, expected=expected):
                with patch('rebuild.listings.range_prior_edital._pdf_text', return_value=pages):
                    rows = classify_prior_history(self.acquire, self.act, careers, time.monotonic() + 10)
                self.assertEqual([row['role_title'] for row in rows], expected)

    def test_wrong_publisher_or_cross_origin_cannot_supply_history(self):
        with patch('rebuild.listings.range_prior_edital._pdf_text',
                   return_value=[PAGES[0].replace(EMPLOYER, 'Outro Instituto')]):
            with self.assertRaisesRegex(SourceFailure, 'publisher_or_date'):
                classify_prior_history(self.acquire, self.act, [CAREER], time.monotonic() + 10)

        self.proofs.clear()
        self.routes[EVENT, ARCHIVE] = '<a href="https://outside.gov.br/edital.pdf">Edital de Abertura</a>'
        with self.assertRaisesRegex(SourceFailure, 'opening_unqualified'):
            classify_prior_history(self.acquire, self.act, [CAREER], time.monotonic() + 10)
        self.assertEqual([proof['url'] for proof in self.proofs], [_ROSTER, HOME, ARCHIVE, EVENT])

    def test_optional_unlisted_history_preserves_authorization_and_coverage(self):
        result = {'official_acts': [self.act], 'gaps': []}
        original_facts = dict(self.act['facts'])

        class Fetch:
            deadline = time.monotonic() + 10

            def __call__(self, url, **options):
                raise SourceFailure('archive_unavailable')

        _collect_historical_results(result, Fetch(), {})
        self.assertEqual(result['gaps'], [])
        self.assertEqual(self.act['facts'], original_facts)
        self.assertEqual(result['historical_coverage'][0]['status'], 'unresolved')

    def test_elapsed_lookup_budget_performs_no_requests(self):
        with self.assertRaisesRegex(SourceFailure, 'lookup_budget_exhausted'):
            classify_prior_history(self.acquire, self.act, [CAREER], time.monotonic() - 1)
        self.assertEqual(self.proofs, [])
