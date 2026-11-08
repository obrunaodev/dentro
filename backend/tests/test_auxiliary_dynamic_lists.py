"""Validate the evidence and bounds for newly observed publication lists."""
import json
import unittest

from collectors.auxiliary_dynamic_lists import additional_publication_lists


class DynamicListTests(unittest.TestCase):
    def setUp(self):
        self.descriptor = {'title_binding': 'displayed_heading', 'publications_pointer': '/files'}
        self.row = {'file': 'notice.pdf', 'title': 'Edital', 'date': '12/12/2026'}
        self.anchors = [{'href': '/documents/notice.pdf', 'title': 'Edital'}]
        self.headings = ['12/12/2026']

    def discover(self, event, anchors=None, headings=None):
        return additional_publication_lists(self.descriptor, json.dumps(event).encode(),
            self.anchors if anchors is None else anchors, self.headings if headings is None else headings)

    def test_discovers_only_unconfigured_nonempty_lists(self):
        event = {'files': [self.row], 'empty': [], 'locations': [{'name': 'BH'}], 'documents': [self.row]}
        self.assertEqual(self.discover(event), [{'pointer': '/documents', 'fields':
            {'file_literal': '/file', 'title': '/title', 'date_literal': '/date'}}])

    def test_requires_unique_rendered_anchor_and_date(self):
        for anchors, headings in (([], self.headings), (self.anchors * 2, self.headings), (self.anchors, [])):
            with self.subTest(anchors=anchors, headings=headings), self.assertRaises(ValueError):
                self.discover({'documents': [self.row]}, anchors, headings)

    def test_rejects_malformed_and_oversized_lists(self):
        events = [{'documents': [self.row, 'notice.pdf']}, {'documents': ['notice.pdf']},
                  {'documents': [self.row] * 65},
                  {f'documents{i}': [self.row] for i in range(4)}]
        for event in events:
            with self.subTest(event=event), self.assertRaises(ValueError):
                self.discover(event)

    def test_legacy_fixed_recipe_does_not_auto_expand(self):
        self.descriptor.pop('title_binding')
        self.assertEqual(self.discover({'documents': [self.row]}), [])
