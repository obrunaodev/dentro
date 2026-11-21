"""Exercise sealed municipal history delivery and duplicate replay on PostgreSQL."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from uuid import uuid4

import psycopg

from .delivery_outbox import _entry
from .municipal_history_delivery import _printed_citations, deliver


class MunicipalPrintedEvidenceTest(TestCase):
    def test_distinguishes_similar_headings_by_agency_and_act(self):
        page = 'CONCURSO PÚBLICO - TESTE\nEDITAL Nº 01/2025\nATO DE REVOGAÇÃO\n'
        page += 'CONCURSO PÚBLICO\nEDITAL OUTRO Nº 01/2025\nPRORROGAÇÃO DO PRAZO DE VALIDADE\n'
        self.assertEqual(_printed_citations([page]), [
            dict(issuer_alias='teste', notice_kind='revocation', number=1, year=2025),
            dict(issuer_alias='outro', notice_kind='validity_extension', number=1, year=2025),
        ])


@skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'Isolated migrated database required')
class MunicipalHistoryDeliveryTest(TestCase):
    def test_dry_run_then_historical_only_and_replay(self):
        alias = 't' + uuid4().hex[:9]
        parent = dict(url='https://example.gov.br/edital', sha256='a' * 64, published_on='2023-01-01',
                      closure=('2023-06-01', 'https://example.gov.br/homologacao'))
        notice = dict(issuer_alias=alias, number=1, year=2023, parent=parent, title='Aviso oficial',
                      source_url='https://example.gov.br/notice', published_on='2026-10-01', sha256='b' * 64,
                      attachment_verified=True)
        with TemporaryDirectory() as temp, psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'],
                                                            autocommit=True) as connection:
            with connection.transaction(force_rollback=True):
                sibling = {**notice, 'source_url': 'https://example.gov.br/other-notice'}
                args = (connection, [notice, sibling], '3106200', Path(temp))
                dry, = deliver(*args, dry_run=True)['dossiers']
                first, = deliver(*args)['dossiers']
                self.assertNotEqual(dry['contest_id'], first['contest_id'])
                self.assertEqual([r['status'] for r in first['results']], ['queued'] * 4)
                for result in first['results']:
                    payload = _entry(connection, result['sequence']).message['payload']
                    self.assertEqual(payload['lifecycle'], 'finalized')
                self.assertEqual({act['source']['url'] for act in payload['acts'] if act['lifecycle'] is None},
                                 {notice['source_url'], sibling['source_url']})
                again, = deliver(*args)['dossiers']
                self.assertEqual(again['contest_id'], first['contest_id'])
                self.assertEqual([r['status'] for r in again['results']], ['replayed'] * 4)
                self.assertEqual({r['sequence'] for r in again['results']}, {first['results'][-1]['sequence']})
