"""Check reviewed act identity boundaries and PostgreSQL signed replay."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import uuid4

import psycopg

from rebuild.events.test_act_snapshots import evidence
from .delivery_outbox import _entry
from .reviewed_parent_batch import _municipal_text, _verify, deliver


class ReviewedEvidenceTest(TestCase):
    def test_similar_reference_number_cannot_satisfy_the_review(self):
        source = {'file':'issue', 'passages':['retifica o edital']}
        _verify(source, 'retifica o edital 17/2028 da carreira de analista', ['17/2028', 'analista'])
        with self.assertRaisesRegex(ValueError, '17/2028'):
            _verify(source, 'retifica o edital 117/2028 da carreira de analista', ['17/2028', 'analista'])

    def test_dom_date_and_issuer_must_agree_with_the_body(self):
        with TemporaryDirectory() as name:
            base = Path(name)
            date = '2028-03-16'
            day = dict(success=True, data=[dict(id=4, dt_publicacao=date)])
            summary = dict(success=True, data=[dict(tipo='A', id=123, descricao='PORTARIA',
                                                    orgao={'nome_orgao':'Órgão titular'})])
            body = dict(success=True, data=dict(id=123, edicao_id=4, titulo_ato='PORTARIA',
                        orgao={'nome_orgao':'Órgão titular'}, conteudo_html='<p>Texto oficial</p>'))
            (base/'day.json').write_text(json.dumps(day))
            (base/'summary.json').write_text(json.dumps(summary))
            source = dict(date_listing='day.json', issue_summary='summary.json', published_on=date,
                          url='https://dom-web.pbh.gov.br/visualizacao/ato/123')
            self.assertIn('Texto oficial', _municipal_text(base, source, json.dumps(body).encode()))
            with self.assertRaises(ValueError):
                _municipal_text(base, source | {'published_on':'2028-03-17'}, json.dumps(body).encode())
            body['data']['orgao']['nome_orgao'] = 'Outro órgão'
            with self.assertRaisesRegex(ValueError, 'differs'):
                _municipal_text(base, source, json.dumps(body).encode())


@skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class ReviewedParentDeliveryTest(TestCase):
    def test_replay_preserves_the_parent_and_does_not_advance_stage_for_amendment(self):
        parent = evidence(uuid4().hex, stage='edital_published')
        parent['identity']['kind'] = 'edital'
        child = evidence(uuid4().hex, stage=None, signed='2026-11-11', refs=[parent])
        child['identity']['kind'] = 'retificacao'
        child['beneficiary'] = parent['beneficiary']
        with psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as db:
            with db.transaction(force_rollback=True):
                args = (db, parent, child)
                assert deliver(*args, dry_run=True)['status'] == 'dry_run'
                done = deliver(*args)
                repeated = deliver(*args)
                self.assertEqual(done['contest_id'], repeated['contest_id'])
                self.assertEqual(repeated['child'], done['child'] | {'status':'replayed'})
                payload = _entry(db, done['child']['sequence']).message['payload']
                self.assertEqual(payload['lifecycle'], 'edital_published')
                self.assertEqual(payload['acts'][-1]['references'], [parent['identity']])
