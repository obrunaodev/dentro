from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.listings import municipal_archive_referrals, range_directory_edition, weekly_journal
from rebuild.transport.http import Response
from rebuild.transport.bodies import retain
from rebuild.listings.test_municipal_archive_referrals import pdf


SCOPE = 'municipal:executive:31:3106200'
PORTAL = 'https://cidade.mg.gov.br/'
ARCHIVE = PORTAL + 'c/semanario-digital/'
ISSUER = 'Prefeitura Municipal de Belo Horizonte'
POST = PORTAL + 'edicao-6/'
PDF = PORTAL + 'arquivo/semanario.pdf'
DAY = date(2026, 11, 9)
PAGE2 = ARCHIVE + 'page/2/'


def html(url, body):
    return Response(url, body.encode(), 200, {'content-type': 'text/html; charset=utf-8'})


def card(day, number, url):
    stamp = f'2026-11-{day:02d}'
    return (f'<article><h2><a href="{url}">Semanário Oficial – Ed. {number}</a></h2>'
            f'<time datetime="{stamp}T15:00:00-03:00">{stamp}</time></article>')


def index(url, rows, next_url=None, issuer=ISSUER):
    next_tag = f'<link rel="next" href="{next_url}">' if next_url else ''
    link = f'<a href="{next_url}">Próximo</a>' if next_url else ''
    return html(url, f'<html><head><title>Arquivo de Semanário Digital - {issuer}</title>{next_tag}</head>'
                f'<body><h1>Navegando: Semanário Digital</h1>{rows}{link}</body></html>')


def post(number=6, day='2026-11-09', url=PDF, more=''):
    body = (f'<header><h1>Semanário Digital – Ed. {number}</h1><span class="date">'
            f'<time datetime="{day}T11:00:00-03:00">{day}</time></span><span class="date-modified">'
            f'<time datetime="2026-11-12T11:00:00-03:00">12/11/2026</time></span></header>'
            f'<article class="post category-semanario-digital"><a href="{url}">Ler</a>{more}</article>')
    return html(POST, body)


class WeeklyJournalTests(TestCase):
    def test_genuine_pdf_replays_through_all_official_parent_edges(self):
        rows = card(9, 6, POST) + card(8, 5, PORTAL+'ed5')
        listing = index(ARCHIVE, rows)
        pages = ['SEMANARIO Oficial Eletronico', 'cidade.mg.gov.br', '09/11/2026  Ano X | Edicao 6']
        wire = {ARCHIVE: listing, POST: post(), PDF: Response(PDF, pdf(pages), 200, {})}
        with TemporaryDirectory() as tmp:
            bodies = Path(tmp).resolve()
            portal = {'root': PORTAL,'authority': ISSUER,'root_sha256': retain(bodies,
                      f'<a href="{ARCHIVE}">Digital</a>'.encode())}
            routes, issues = municipal_archive_referrals.qualify(SCOPE, portal, DAY, bodies, monotonic()+12,
                                                                lambda url, deadline: wire[url], [])
            self.assertEqual(issues, [])
            proof = routes[0][3]['daily_reader']
            self.assertEqual(proof['state'], 'ready')
            profile = {'edition_scope': SCOPE, 'edition_issuer': ISSUER, 'edition_journal': proof['edition_journal']}
            wire[ARCHIVE] = index(ARCHIVE, card(10, 7, PORTAL+'ed7'), PAGE2)
            wire[PAGE2] = index(PAGE2, rows)
            receipts = []
            def fetch(url, **options):
                response = wire[url]
                receipts.append({'url': url, 'parent': options.get('parent'), 'status': 200, 'method': 'GET',
                                 'sha256': retain(bodies, response.raw)})
                return response
            fetch.directory = bodies
            result = range_directory_edition.scan(ARCHIVE, DAY, fetch, profile, monotonic()+12)
            edition, = result['editions']
            self.assertEqual([r['parent'] for r in receipts], [None, ARCHIVE, PAGE2, POST])
            self.assertEqual(weekly_journal.replay_parent(wire[ARCHIVE], edition, DAY, ISSUER, receipts, bodies), POST)
            receipts[2]['parent'] = ARCHIVE
            with self.assertRaisesRegex(ValueError, 'parent_mismatch'):
                weekly_journal.replay_parent(wire[ARCHIVE], edition, DAY, ISSUER, receipts, bodies)

    def test_conflicting_scope_edition_time_and_download_are_held(self):
        row = card(9, 6, POST) + card(8, 5, PORTAL+'ed5')
        with self.assertRaisesRegex(ValueError, 'owner_or_archive'):
            weekly_journal.journal(index(ARCHIVE, row, issuer=ISSUER+' do Norte'), SCOPE, ISSUER, PORTAL)
        for changed in (post(number=7), post(day='2026-11-10'), post(url='https://example.net/ed.pdf'),
                        post(more='<a href="/extra.pdf">Outro original</a>')):
            with self.assertRaises(ValueError):
                weekly_journal.original(changed, '6', DAY)
        probe = {'issuer_portal': PORTAL}
        for lines in [('Outro Diário', 'cidade.mg.gov.br', '09/11/2026 Edicao 6'),
                      ('Semanario Oficial Eletronico','vizinha.mg.gov.br','09/11/2026 Edicao 6'),
                      ('Semanario Oficial Eletronico','cidade.mg.gov.br','09/11/2026 Edicao 60')]:
            with self.assertRaisesRegex(ValueError, 'printed_owner_day_or_issue'):
                weekly_journal.verify_pdf(['\n'.join(lines)], probe, DAY, '6')

    def test_archive_requires_day_boundary_all_numbered_issues_and_matching_times(self):
        rows = card(9, 7, PORTAL+'extra') + card(9, 6, POST) + card(8, 5, PORTAL+'ed5')
        observed = weekly_journal.editions(index(ARCHIVE, rows), DAY, ISSUER, {})
        self.assertEqual([r[0] for r in observed], ['7', '6'])
        for invalid in (card(9, 6, POST), rows.replace('Ed. 7', 'Categoria'), rows.replace('Ed. 7', 'Ed. 6'),
                        rows.replace('2026-11-09T', '2026-11-10T')):
            with self.assertRaises(ValueError):
                weekly_journal.editions(index(ARCHIVE, invalid), DAY, ISSUER, {})
        self.assertEqual(weekly_journal.editions(index(ARCHIVE, card(8, 5, POST)), DAY, ISSUER, {}), [])
