from copy import deepcopy
from datetime import datetime, timezone
import json
from unittest import TestCase

from tools.observe_public_openings import capture, observe_page


class CandidateOpeningSnapshot(TestCase):
    def setUp(self):
        self.source='https://diario.example.gov.br/edicao.pdf'
        self.item=dict(contest_id='a',revision=4,institution='Câmara de Exemplo',
                       match='confirmed',acts=[dict(act_id='e',identifier='2/2026',
                       published_on='2026-10-10',source_url=self.source)])
        self.signed={'a':dict(revision=4,issuer='Câmara de Exemplo',scope='municipal:legislative:35:3500000',
                     openings={'e':['2/2026','2026-10-10',self.source]},receipt='iaia-events/50/hash')}

    def test_preserves_the_time_seen_and_keeps_history_out_of_current_score(self):
        current={**self.item,'match':'unresolved'}
        past={**self.item,'contest_id':'b'}
        def fetch(url):
            return json.dumps(dict(scope='nationwide',items=[past if 'history=1' in url else current],
                                   next_cursor=None)).encode()
        now=datetime(2026,11,27,tzinfo=timezone.utc)
        result=capture('http://localhost',fetch,lambda keys:{keys[0][0]:self.signed['a']},lambda:now)
        row,=result['public']
        self.assertEqual((row['lane'],row['observed_at'],row['published_on']),
                         ('to_confirm',now.isoformat(),'2026-10-10'))
        self.assertEqual([r['contest_id'] for r in result['historical']],['b'])
        self.assertFalse('mode' in row)

    def test_missing_receipts_wrong_revisions_and_same_number_different_original_fail(self):
        bad=deepcopy(self.signed)
        bad['a']['openings']['e'][2]+='?version=2'
        for receiver in ({},bad,{'a':{**self.signed['a'],'revision':3}}):
            with self.subTest(receiver=receiver),self.assertRaises(ValueError):
                observe_page([self.item],receiver,'http://localhost','hash','2026-11-27T12:00:00Z')

    def test_cursor_replay_or_duplicate_contest_fails_the_capture(self):
        def fetch(url):
            return json.dumps(dict(scope='nationwide',items=[self.item],next_cursor='a')).encode()
        with self.assertRaisesRegex(ValueError,'recurred'):
            capture('http://localhost',fetch,lambda keys:self.signed,lambda:datetime.now(timezone.utc))
