import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from runtime.gpu_lock import GPUBusy, gpu_lease


class GPUAdmissionTest(unittest.TestCase):
    def test_consumers_wait_and_execute_in_ticket_order(self):
        with tempfile.TemporaryDirectory() as folder:
            order, errors = [], []
            def work(name):
                try:
                    with gpu_lease(folder, timeout=3):
                        order.append(name)
                        time.sleep(.05)
                except Exception as error:
                    errors.append(error)
            with gpu_lease(folder):
                first = threading.Thread(target=work, args=('first',)); first.start()
                deadline = time.monotonic() + 2
                while len(list(Path(folder).glob('*.ticket'))) < 2 and time.monotonic() < deadline:
                    time.sleep(.01)
                second = threading.Thread(target=work, args=('second',)); second.start()
                time.sleep(.05)
                self.assertEqual(order, [])
            first.join(4); second.join(4)
            self.assertEqual(errors, [])
            self.assertEqual(order, ['first', 'second'])
            self.assertEqual(list(Path(folder).glob('*.ticket')), [])

    def test_a_crashed_owner_ticket_does_not_block_the_queue(self):
        with tempfile.TemporaryDirectory() as folder:
            abandoned = Path(folder) / '00000000000000000000-dead.ticket'
            abandoned.write_text('')
            with gpu_lease(folder, timeout=1):
                self.assertFalse(abandoned.exists())

    def test_wait_timeout_does_not_release_another_consumers_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            with gpu_lease(folder):
                with self.assertRaises(GPUBusy):
                    with gpu_lease(folder, timeout=.05):
                        self.fail('A second consumer entered the GPU section')
            with gpu_lease(folder, timeout=1):
                pass

    def test_exception_releases_admission(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, 'failure'):
                with gpu_lease(folder):
                    raise RuntimeError('failure')
            with gpu_lease(folder, timeout=1):
                pass
