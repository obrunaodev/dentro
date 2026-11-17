from copy import deepcopy
import unittest

from rebuild.blind.handoff_pdf_limits import HTML_BYTES, INVOCATION_BYTES, reserve_task
from rebuild.evidence.spool import MAX_PUBLIC_PDF_BYTES


class HandoffPDFBudgetTests(unittest.TestCase):
    def setUp(self):
        self.identity = 'a' * 64
        self.task = {'kind': 'document', 'event': True, 'date': '2026-11-10', 'document_id': self.identity}
        self.documents = {self.identity: {'publication_id': self.identity, 'publication_date': self.task['date'],
                                          'candidate_kind': 'attachment'}}

    def test_dated_exact_document_reserves_whole_pdf_limit(self):
        self.assertEqual(reserve_task(self.task, self.documents, INVOCATION_BYTES, enabled=True), (MAX_PUBLIC_PDF_BYTES, True))
        self.assertIsNone(reserve_task(self.task, self.documents, MAX_PUBLIC_PDF_BYTES - 1, enabled=True))
        self.assertEqual(reserve_task(self.task, self.documents, HTML_BYTES, enabled=False), (HTML_BYTES, False))

    def test_unknown_date_and_unrelated_tasks_keep_the_html_ceiling(self):
        for key, value in (('event', False), ('kind', 'event'), ('date', '2026-11-11'), ('date', '2026-02-30'),
                           ('document_id', 'b' * 64)):
            with self.subTest(key=key, value=value):
                task = {**self.task, key: value}
                self.assertEqual(reserve_task(task, self.documents, HTML_BYTES, enabled=True), (HTML_BYTES, False))
        altered = deepcopy(self.documents)
        altered[self.identity]['candidate_kind'] = 'listing'
        self.assertEqual(reserve_task(self.task, altered, HTML_BYTES, enabled=True), (HTML_BYTES, False))
