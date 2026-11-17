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
        source = fixture.TestPBHRecruitment()
        source.setUp()
        self.receipts, self.bodies = {}, RetainedBodies()

        def fetch(url, *, parent=None):
            response = source.fetch(url, parent=parent)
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


if __name__ == '__main__':
    unittest.main()
