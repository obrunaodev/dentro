from copy import deepcopy
import unittest

from rebuild.blind.handoff_pdf_limits import HTML_BYTES, INVOCATION_BYTES, REVIEWED_INVOCATION_BYTES, reserve_task
from rebuild.blind.test_handoff import EVENT, POLICY
from rebuild.transport.spool import MAX_PUBLIC_PDF_BYTES, MAX_REVIEWED_PDF_BYTES


class HandoffPDFBudgetTests(unittest.TestCase):
    def setUp(self):
        self.identity = 'a' * 64
        self.task = {'kind': 'document', 'event': True, 'date': '2026-11-10', 'document_id': self.identity}
        self.documents = {self.identity: {'publication_id': self.identity, 'publication_date': self.task['date'],
                                          'candidate_kind': 'attachment'}}

    def test_dated_exact_document_reserves_whole_pdf_limit(self):
        self.assertEqual(reserve_task(self.task, self.documents, 0, enabled=True), (MAX_PUBLIC_PDF_BYTES, True))
        self.assertIsNone(reserve_task(self.task, self.documents, INVOCATION_BYTES - MAX_PUBLIC_PDF_BYTES + 1, enabled=True))
        self.assertEqual(reserve_task(self.task, self.documents, 0, enabled=False), (HTML_BYTES, False))

    def test_unknown_date_and_unrelated_tasks_keep_the_html_ceiling(self):
        for key, value in (('event', False), ('kind', 'event'), ('date', '2026-11-11'), ('date', '2026-02-30'),
                           ('document_id', 'b' * 64)):
            with self.subTest(key=key, value=value):
                task = {**self.task, key: value}
                self.assertEqual(reserve_task(task, self.documents, 0, enabled=True), (HTML_BYTES, False))
        altered = deepcopy(self.documents)
        altered[self.identity]['candidate_kind'] = 'listing'
        self.assertEqual(reserve_task(self.task, altered, 0, enabled=True), (HTML_BYTES, False))

    def test_reviewed_edge_needs_the_exact_parent_and_attachment_url(self):
        bank = 'https://banca.org.br/events/7'
        for parent, url, limit in (
                (EVENT, EVENT + '/download?id=9', MAX_REVIEWED_PDF_BYTES),
                (bank, 'https://files.org.br/public/9.pdf', MAX_REVIEWED_PDF_BYTES),
                (bank, bank + '/download?id=9', MAX_PUBLIC_PDF_BYTES)):
            with self.subTest(url=url):
                task = {**self.task, 'url': url, 'parent': parent}
                self.documents[self.identity]['listing_origins'] = [{'official_url': url, 'listing_url': parent}]
                self.assertEqual(reserve_task(task, self.documents, 0, enabled=True, policy=POLICY), (limit, True))
                other = {**task, 'parent': parent + '/other'}
                self.assertEqual(reserve_task(other, self.documents, 0, enabled=True, policy=POLICY), (MAX_PUBLIC_PDF_BYTES, True))
                self.assertIsNone(reserve_task(task, self.documents, REVIEWED_INVOCATION_BYTES - limit + 1,
                                               enabled=True, policy=POLICY))
