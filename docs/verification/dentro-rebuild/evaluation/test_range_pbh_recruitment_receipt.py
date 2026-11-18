import unittest

from range_pbh_recruitment_receipt import verify_pbh_recruitment
from rebuild.institutions.source import digest
from rebuild.listings import test_range_pbh_recruitment as fixture
from rebuild.listings.range_pbh_recruitment import HOME, scan_pbh_recruitment


class RetainedBodies(dict):
    def read(self, key):
        return self[key]


class TestPBHReceipt(unittest.TestCase):
    def setUp(self):
        self.source = fixture.TestPBHRecruitment()
        self.source.setUp()
        self.scan()

    def scan(self):
        self.receipts, self.bodies = {}, RetainedBodies()

        def fetch(url, *, parent=None):
            response = self.source.fetch(url, parent=parent)
            key = digest(response.raw)
            self.bodies[key] = response.raw
            self.receipts[url] = parent, key
            return response

        self.result = scan_pbh_recruitment(HOME, fixture.WINDOW, fetch, fixture.PROFILE)
        self.result.update(root_url=HOME, window=[day.isoformat() for day in fixture.WINDOW])

    def test_recomputes_scope_date_and_attachment_leads(self):
        verify_pbh_recruitment(self.result, self.receipts, self.bodies)

    def test_rejects_omitted_positive_attachment(self):
        self.result['publications'] = [p for p in self.result['publications'] if p['url'] != fixture.CONTEST]
        with self.assertRaisesRegex(ValueError, 'Reported PBH archive leads differ'):
            verify_pbh_recruitment(self.result, self.receipts, self.bodies)

    def test_rejects_omitted_page_without_gap(self):
        self.result['archive_coverage'][0]['pages'].clear()
        with self.assertRaisesRegex(ValueError, 'PBH roster details missing without a gap'):
            verify_pbh_recruitment(self.result, self.receipts, self.bodies)

    def test_rejects_different_window(self):
        self.result['window'][0] = '2026-11-01'
        with self.assertRaisesRegex(ValueError, 'PBH recruitment filter URL differs'):
            verify_pbh_recruitment(self.result, self.receipts, self.bodies)

    def test_replays_original_company_exclusion(self):
        cohort = self.result['archive_coverage'][0]
        cohort['excluded_company_urls'] = cohort.pop('listed_company_urls')
        cohort['pages'] = [page for page in cohort['pages'] if page['url'] != fixture.COMPANY]
        other = self.result['archive_coverage'][1]
        other['excluded_company_urls'] = other.pop('listed_company_urls')
        verify_pbh_recruitment(self.result, self.receipts, self.bodies)

    def test_rejects_duplicate_modern_publication(self):
        self.result['publications'].append(self.result['publications'][0])
        with self.assertRaisesRegex(ValueError, 'Reported PBH archive leads differ'):
            verify_pbh_recruitment(self.result, self.receipts, self.bodies)

    def test_rejects_unverified_issuer_or_modality_on_lead(self):
        for field in ('issuer_route', 'modality'):
            with self.subTest(field=field):
                self.scan()
                self.result['publications'][0][field] = 'different'
                with self.assertRaisesRegex(ValueError, 'Reported PBH archive leads differ'):
                    verify_pbh_recruitment(self.result, self.receipts, self.bodies)

    def test_preserves_opening_with_recomputed_attachment_gap(self):
        self.source.bodies[fixture.SELECTION] = self.source.bodies[fixture.SELECTION].replace('<th>Data</th>', '<th>Alterado</th>')
        self.scan()
        verify_pbh_recruitment(self.result, self.receipts, self.bodies)
        self.result['gaps'].pop()
        with self.assertRaisesRegex(ValueError, 'Unverified PBH attachment rows require a coverage gap'):
            verify_pbh_recruitment(self.result, self.receipts, self.bodies)

    def test_verifies_alias_count_against_retained_dates_and_links(self):
        rows = [fixture.attachment('Publicado', '04/11/2026', file=fixture.FILE),
                fixture.attachment('Alias', 'nenhum', file=fixture.FILE)]
        self.source.bodies[fixture.CONTEST] = fixture.detail(fixture.CONTEST_MODE, '29/03/2025', '', attachments=rows)
        self.scan()
        verify_pbh_recruitment(self.result, self.receipts, self.bodies)
        self.result['archive_coverage'][0]['pages'][0]['undated_aliases'] = 0
        with self.assertRaisesRegex(ValueError, 'PBH attachment inventory counts differ'):
            verify_pbh_recruitment(self.result, self.receipts, self.bodies)


if __name__ == '__main__':
    unittest.main()
