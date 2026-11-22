import json
from unittest import TestCase

from rebuild.institutions.source import canonical, digest
from rebuild.listings.source_scout import from_checkpoint, propose


CASE = dict(state='partial',root='https://authority.example.gov.br/',
            failed_url='https://authority.example.gov.br/old',
            authority='Reviewed authority',reason='date_window_unqualified')


def response(url, searches=1, observed=True):
    output = f'{url} https://authority.example.gov.br/notice' if observed else ''
    rows = [{'type':'tool_use','part':{'tool':'websearch',
             'state':{'status':'completed','output':output}}}] * searches
    rows.append({'type':'text','part':{'text':json.dumps(
        {'candidate_url':url,'citation_url':'https://authority.example.gov.br/notice'})}})
    return b'\n'.join(json.dumps(row).encode() for row in rows)


class ScoutTests(TestCase):
    def test_verified_and_budget_exhausted_are_distinct(self):
        self.assertEqual(propose(CASE | {'state':'checked'},None)['status'],'skipped')
        for searches in (0,2):
            result = propose(CASE,lambda _: response('https://authority.example.gov.br/new',searches))
            self.assertEqual(result['status'],'held')

    def test_accepts_only_a_distinct_official_proposal(self):
        new = 'https://authority.example.gov.br/new'
        self.assertEqual(propose(CASE,lambda _: response(new))['candidate_url'],new)
        for url in (CASE['root'],CASE['failed_url'],'https://aggregator.example.org/list'):
            self.assertEqual(propose(CASE,lambda _: response(url))['status'],'held')
        self.assertEqual(propose(CASE,lambda _: response(new,observed=False))['reason'],
                         'proposal_not_observed_in_search')

    def test_checkpoint_path_checks_digest_and_matches_the_requested_gap(self):
        stamp = '2026-11-09'
        result = dict(state='partial',root_url=CASE['root'],window=[stamp,stamp],day=stamp,
                      gaps=[dict(url=CASE['failed_url'],reason=CASE['reason'])])
        entry = dict(run_id='a'*64,input_digest='b'*64,receipt_digest=digest(canonical(result)),result=result)
        self.assertEqual(from_checkpoint(canonical(entry),CASE['authority'],CASE['failed_url']),CASE)
        with self.assertRaisesRegex(ValueError,'digest'):
            from_checkpoint(canonical(entry | {'receipt_digest':'c'*64}),CASE['authority'],CASE['failed_url'])
