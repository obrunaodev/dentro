"""Verify the explicit sender response-loss boundary without database mutation."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import uuid

from psycopg.pq import TransactionStatus

from rebuild.catalog.delivery_outbox import DeliveryHeld
from rebuild.catalog.publisher import send
from rebuild.delivery.contract import ContractError, digest


def _selection_connection(layout, row=None):
    connection = MagicMock()
    connection.info.transaction_status = TransactionStatus.IDLE
    connection.execute.side_effect = [None, MagicMock(**{'fetchone.return_value': (1,)}),
                                      MagicMock(**{'fetchone.return_value': layout}),
                                      MagicMock(**{'fetchone.return_value': row})]
    return connection


class LostResponseTests(unittest.TestCase):
    def test_loss_closes_response_before_read_or_ack_transaction(self):
        fixture = json.loads(Path(__file__).with_name('synthetic.json').read_text())
        message = {'schema_version': '1.0.0', 'message_id': str(uuid.uuid4()),
                   'kind': 'catalog_revision', 'subject': 'iaia-transfer', 'audience': 'vps-transfer',
                   'stream': 'iaia-events', 'sequence': 1,
                   'payload_digest': digest(fixture['payload']), 'payload': fixture['payload']}
        row = (message['sequence'], message['message_id'], message, digest(message), None)
        connection = _selection_connection((False, False, False, False, False, 4), row)
        response = MagicMock()
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        with tempfile.TemporaryDirectory() as directory:
            credential = Path(directory) / 'credential'
            credential.write_text(json.dumps({'epoch': 1, 'key': 'ab' * 32}))
            credential.chmod(0o600)
            with patch.dict(os.environ, {'TRANSFER_TOKEN_FILE': str(credential)}), patch('rebuild.catalog.publisher.urllib.request.build_opener', return_value=opener):
                with self.assertRaisesRegex(ConnectionError, 'Injected lost response after receiver HTTP status'):
                    send(connection, 'http://api:8000', lose_response=True)
        opener.open.assert_called_once()
        response.close.assert_called_once()
        response.read.assert_not_called()
        connection.transaction.assert_called_once()
        self.assertEqual(connection.execute.call_count, 4)

    def test_non_boolean_fault_flag_is_rejected_before_io(self):
        connection = MagicMock()
        with self.assertRaisesRegex(ValueError, 'Invalid response-loss injection flag'):
            send(connection, 'http://api:8000', lose_response='yes')
        connection.execute.assert_not_called()

    def test_existing_job_does_not_deliver_non_v1_outbox_rows(self):
        row = (1, str(uuid.uuid4()), {'schema_version': '2.0.0'}, 'a' * 64, None)
        connection = _selection_connection((False, False, False, False, False, 4), row)
        with patch('rebuild.catalog.publisher.urllib.request.build_opener') as opener:
            with self.assertRaisesRegex(ContractError, 'Synthetic sender requires a v1 catalog envelope'):
                send(connection, 'http://api:8000')
        opener.assert_not_called()
        connection.transaction.assert_called_once()

    def test_legacy_head_with_ack_timestamp_but_no_receipt_stops_before_http(self):
        fixture = json.loads(Path(__file__).with_name('synthetic.json').read_bytes())
        payload = fixture['payload']
        message = {'schema_version': '1.0.0', 'message_id': str(uuid.uuid4()),
                   'kind': 'catalog_revision', 'subject': 'iaia-transfer', 'audience': 'vps-transfer',
                   'stream': 'iaia-events', 'sequence': 1, 'payload_digest': digest(payload), 'payload': payload}
        row = (1, message['message_id'], message, digest(message), datetime.now(timezone.utc))
        connection = _selection_connection((False, False, False, False, False, 4), row)
        with patch('rebuild.catalog.publisher.urllib.request.build_opener') as opener:
            with self.assertRaisesRegex(DeliveryHeld, 'legacy_ack_timestamp_without_receipt'):
                send(connection, 'http://api:8000')
        opener.assert_not_called()
        connection.transaction.assert_called_once()

    def test_existing_job_rejects_transitional_official_schema_before_reading_legacy(self):
        for layout in ((True, False, False, False, False, 76), (True, True, True, True, False, 80),
                       (False, False, False, False, False, 81), (True, True, True, True, True, 80)):
            with self.subTest(layout=layout):
                connection = _selection_connection(layout)
                with patch('rebuild.catalog.publisher.urllib.request.build_opener') as opener:
                    with self.assertRaisesRegex(DeliveryHeld, 'incomplete_mixed_delivery_schema'):
                        send(connection, 'http://api:8000')
                opener.assert_not_called()
                self.assertEqual(connection.execute.call_count, 3)


if __name__ == '__main__':
    unittest.main()
