"""Verify historical enqueue rejects invalid external arguments before database I/O."""
import contextlib
import io
import unittest
from unittest.mock import MagicMock, patch

from rebuild.catalog.publisher import enqueue_revision
from rebuild.delivery.contract import ContractError
from rebuild.catalog.withdrawal import main


class HistoricalInputTests(unittest.TestCase):
    def test_invalid_identity_revision_or_fault_flag_never_opens_transaction(self):
        for contest, revision, flag in (
                ('../contest',1,False), ('',1,False), (None,1,False),
                ('syn-valid',True,False), ('syn-valid',0,False), ('syn-valid',1.0,False),
                ('syn-valid',2**53,False), ('syn-valid',1,'yes')):
            with self.subTest(contest=contest, revision=revision, flag=flag):
                connection = MagicMock()
                with self.assertRaises((ContractError,ValueError)):
                    enqueue_revision(connection, contest, revision, fail_before_commit=flag)
                connection.execute.assert_not_called()
                connection.transaction.assert_not_called()

    def test_drill_send_performs_io_before_reporting_commit(self):
        connection = MagicMock()
        with patch('sys.argv',['withdrawal.py','send']), patch('rebuild.catalog.withdrawal.connect',return_value=connection), patch('rebuild.catalog.withdrawal.send',return_value=True) as send:
            with contextlib.redirect_stdout(io.StringIO()):
                main()
        send.assert_called_once_with(connection.__enter__.return_value,'http://api:8000')


if __name__ == '__main__':
    unittest.main()
