"""Verify the explicit sender response-loss boundary without database mutation."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import uuid

from publisher import send
from wire import ContractError, digest


class LostResponseTests(unittest.TestCase):
    def test_loss_closes_response_before_read_or_ack_transaction(self):
        fixture = json.loads(Path(__file__).with_name('synthetic.json').read_text())
        message = {'schema_version': '1.0.0', 'message_id': str(uuid.uuid4()),
                   'kind': 'catalog_revision', 'subject': 'iaia-transfer', 'audience': 'vps-transfer',
                   'stream': 'iaia-events', 'sequence': 1,
                   'payload_digest': digest(fixture['payload']), 'payload': fixture['payload']}
        connection = MagicMock()
        connection.execute.return_value.fetchone.return_value = (message,)
        response = MagicMock()
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        with tempfile.TemporaryDirectory() as directory:
            credential = Path(directory) / 'credential'
            credential.write_text(json.dumps({'epoch': 1, 'key': 'ab' * 32}))
            credential.chmod(0o600)
            with patch.dict(os.environ, {'TRANSFER_TOKEN_FILE': str(credential)}), patch('publisher.urllib.request.build_opener', return_value=opener):
                with self.assertRaisesRegex(ConnectionError, 'Injected lost response after receiver HTTP status'):
                    send(connection, 'http://api:8000', lose_response=True)
        opener.open.assert_called_once()
        response.close.assert_called_once()
        response.read.assert_not_called()
        connection.transaction.assert_not_called()
        self.assertEqual(connection.execute.call_count, 1)
        connection.commit.assert_called_once()

    def test_non_boolean_fault_flag_is_rejected_before_io(self):
        connection = MagicMock()
        with self.assertRaisesRegex(ValueError, 'Invalid response-loss injection flag'):
            send(connection, 'http://api:8000', lose_response='yes')
        connection.execute.assert_not_called()

    def test_existing_job_does_not_deliver_non_v1_outbox_rows(self):
        connection = MagicMock()
        connection.execute.return_value.fetchone.return_value = ({'schema_version': '2.0.0'},)
        with patch('publisher.urllib.request.build_opener') as opener:
            with self.assertRaisesRegex(ContractError, 'Synthetic sender requires a v1 catalog envelope'):
                send(connection, 'http://api:8000')
        opener.assert_not_called()
        connection.commit.assert_called_once()
        connection.transaction.assert_not_called()


if __name__ == '__main__':
    unittest.main()
