"""Regression tests for the evaluation harness, not the future application."""
import copy
import tempfile
import unittest
from pathlib import Path

from a1_score import KEY, exact, read_json, score, validate_frozen


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self.key = read_json(KEY)
        self.submission = {
            'schema_version': 1,
            'publications': [{'evidence_url': p['identifiers'][0]['url'],
                              'evidence_locator': p['identifiers'][0]['locator']}
                             for p in self.key['publications']],
            'results': [{'case_id': c['id'], 'outcome': copy.deepcopy(c['expected'])}
                        for c in self.key['cases']],
        }

    def test_oracle_and_order_independence(self):
        validate_frozen(self.key, KEY.parents[4])
        self.submission['publications'].reverse()
        self.submission['results'].reverse()
        report = score(self.key, self.submission)
        self.assertTrue(report['all_decidable_pass'])
        self.assertEqual(len(report['publications']['found']), 38)

    def test_empty_submission_is_missing_not_unknown(self):
        report = score(self.key, {'schema_version': 1, 'publications': [], 'results': []})
        self.assertFalse(report['all_decidable_pass'])
        self.assertEqual(len(report['publications']['missed']), 38)
        self.assertTrue(all(d['status'] == 'missing' for d in report['controls']['decisions']))

    def test_unknown_cannot_pass_false(self):
        row = next(r for r in self.submission['results'] if r['case_id'] == 'synthetic:history-recovery')
        row['outcome']['active_catalog'] = 'unresolved'
        self.assertFalse(score(self.key, self.submission)['all_decidable_pass'])
        row['outcome']['active_catalog'] = 0
        self.assertFalse(score(self.key, self.submission)['all_decidable_pass'])
        self.assertFalse(exact({'a': [True]}, {'a': [1]}))

    def test_mirror_observation_does_not_add_act(self):
        self.submission['publications'].append(self.submission['publications'][0])
        report = score(self.key, self.submission)['publications']
        self.assertEqual(len(report['found']), 38)
        self.assertEqual(len(report['duplicate_observations']), 1)

    def test_shared_page_needs_locator(self):
        shared = next(a for p in self.key['publications'] for a in p['identifiers'] if a['locator_required'])
        self.submission['publications'] = [{'evidence_url': shared['url']}]
        report = score(self.key, self.submission)['publications']
        self.assertEqual(report['found'], [])
        self.assertEqual(report['ambiguous_observations'], [0])

    def test_container_urls_cannot_prove_an_act(self):
        for suffix in ['/concurso/inb2026', '/ObterEdicaoPorId/331316']:
            url = next(a['url'] for p in self.key['publications']
                       for a in p['identifiers'] if a['url'].endswith(suffix))
            self.submission['publications'] = [{'evidence_url': url}]
            report = score(self.key, self.submission)['publications']
            self.assertEqual(report['found'], [])
            self.assertEqual(report['ambiguous_observations'], [0])

    def test_direct_ufu_pdf_matches_without_prose_locator(self):
        publication = next(p for p in self.key['publications'] if p['id'] == 'ufu-123-ret4')
        self.submission['publications'] = [{'evidence_url': publication['identifiers'][0]['url']}]
        self.assertEqual(score(self.key, self.submission)['publications']['found'], ['ufu-123-ret4'])

    def test_negative_active_inclusion_fails(self):
        row = next(r for r in self.submission['results'] if r['case_id'] == 'real:dom-493906')
        row['outcome']['active_catalog'] = True
        self.assertFalse(score(self.key, self.submission)['all_decidable_pass'])

    def test_new_act_on_known_edition_is_unmapped_extra(self):
        alias = next(a for p in self.key['publications'] for a in p['identifiers']
                     if '/ObterEdicaoPorId/' in a['url'])
        self.submission['publications'].append({'evidence_url': alias['url'],
                                               'evidence_locator': 'different new act on page99'})
        report = score(self.key, self.submission)
        self.assertTrue(report['all_decidable_pass'])
        self.assertEqual(len(report['publications']['unmapped_observations_needing_adjudication']), 1)

    def test_verified_alternate_origins(self):
        for publication in self.key['publications']:
            if publication['id'].startswith('unimontes'):
                alias = next(a for a in publication['identifiers'] if '/ObterEdicaoPorId/' in a['url'])
            elif publication['id'] == 'dom-494074':
                alias = next(a for a in publication['identifiers'] if a['url'].endswith('/arquivos/1'))
            elif publication['id'].startswith('cpnu2-enap'):
                alias = next(a for a in publication['identifiers'] if a['url'].endswith('/cpnu2'))
            else:
                continue
            self.submission['publications'] = [{'evidence_url': alias['url'], 'evidence_locator': alias['locator']}]
            self.assertEqual(score(self.key, self.submission)['publications']['found'], [publication['id']])

    def test_unknown_extra_is_not_false_positive(self):
        self.submission['publications'].append({'evidence_url': 'https://example.invalid/unscored'})
        report = score(self.key, self.submission)
        self.assertTrue(report['all_decidable_pass'])
        self.assertEqual(report['publications']['unmapped_observations_needing_adjudication'],
                         [{'index': 38, 'evidence_url': 'https://example.invalid/unscored',
                           'evidence_locator': None}])

    def test_duplicate_and_invalid_rows_rejected(self):
        self.submission['results'].append(self.submission['results'][0])
        with self.assertRaisesRegex(ValueError, 'duplicate case'):
            score(self.key, self.submission)
        with self.assertRaisesRegex(ValueError, 'requires schema_version'):
            score(self.key, {})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bad.json'
            path.write_text('{"a": 1, "a": 2}')
            with self.assertRaisesRegex(ValueError, 'duplicate JSON key'):
                read_json(path)

    def test_mutated_frozen_hash_rejected(self):
        self.key['frozen_files'][0]['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'frozen file changed'):
            validate_frozen(self.key, KEY.parents[4])


if __name__ == '__main__':
    unittest.main()
