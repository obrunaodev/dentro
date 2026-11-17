"""Reject misplaced dates, promoted scopes and unrooted TJMG consultation claims."""
from hashlib import sha256
from textwrap import dedent
import unittest

from tjmg_archive_evidence import DAY, INDEX, JOURNAL, PORTAL, verify_tjmg_consultation


DATE = '2026-11-03'
BODY_URL = INDEX + '?dia=0311&completa=2inst%7Cadm'
WINDOW = ['2026-11-02', '2026-11-08']
FORM = dedent('''\
    <form method="get" action="index.jsp" name="pesquisa">
      <select name="dia"><option value="0311" {selected}>03/11/2026 - Terça</option></select>
      <select name="completa"><option value="2inst|adm" {selected}>Administrativo</option></select>
    </form>''')


class _Bodies(dict):
    def read(self, key):
        return self[key]


class TJMGConsultationEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.receipts, self.bodies = {}, _Bodies()
        self._retain(JOURNAL, PORTAL, f'<a href="{DAY}">Todas as Edições</a><a href="{INDEX}">Versão em HTML</a>')
        self._retain(DAY, JOURNAL, '<input name="captcha_text">')
        self._retain(INDEX, JOURNAL, '<html>' + FORM.format(selected='') + '</html>')
        self.coverage = {'caderno': 'administrativo', 'url': INDEX, 'listing_urls': [INDEX], 'status': 'available',
                         'window': WINDOW, 'date_basis': 'edition_date', 'edition_dates': [DATE], 'pages': []}
        self.result = {'root': {'id': 'mg-judiciary'}, 'window': WINDOW, 'archive_coverage': [self.coverage,
                       {'kind': 'official_gazette_edition_calendar', 'caderno': 'administrativo', 'edition_dates': [DATE]}],
                       'gaps': [{'reason': 'tjmg_signed_pdf_captcha', 'url': DAY, 'kind': 'edition_body'}]}
        self._edition('03/11/2026')

    def _retain(self, url, parent, body):
        raw = body.encode('latin-1')
        key = sha256(raw).hexdigest()
        self.receipts[url] = (parent, key)
        self.bodies[key] = raw
        return key

    def _edition(self, body_date):
        content = f'<div class="corpo" align="justify"><p>PRESIDÊNCIA</p><p>Gabinete</p><p>{body_date}</p><p>Ato</p></div>'
        page = '<html>' + FORM.format(selected='selected') + content + '</html>'
        key = self._retain(BODY_URL, INDEX, page)
        self.coverage['pages'] = [{'date': DATE, 'url': BODY_URL, 'sha256': key}]

    def _verify(self):
        verify_tjmg_consultation(self.coverage, self.result, self.receipts, self.bodies)

    def test_accepts_only_the_bounded_consultation_evidence(self):
        self._verify()
        self.coverage['caderno'] = 'editais'
        with self.assertRaisesRegex(ValueError, 'exceeds'):
            self._verify()

    def test_rejects_an_admin_body_with_the_wrong_date(self):
        self._edition('03/11/2025')
        with self.assertRaisesRegex(ValueError, 'does not contain'):
            self._verify()

    def test_rejects_missing_publisher_link(self):
        self._retain(JOURNAL, PORTAL, f'<a href="{DAY}">Todas as Edições</a>')
        with self.assertRaisesRegex(ValueError, 'does not link'):
            self._verify()

    def test_rejects_dropping_the_signed_pdf_gap(self):
        self.result['gaps'] = []
        with self.assertRaisesRegex(ValueError, 'signed PDF gap'):
            self._verify()

    def test_requires_each_offered_edition_to_have_a_body_or_an_explicit_gap(self):
        self.coverage.update(pages=[], edition_dates=[], status='partial')
        with self.assertRaisesRegex(ValueError, 'differ'):
            self._verify()
        self.result['gaps'].append({'kind': 'html_consultation', 'caderno': 'administrativo', 'date': DATE})
        self._verify()
