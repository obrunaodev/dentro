import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from runtime.gpu_lock import GPUBusy, gpu_lease


class GPUAdmissionTest(unittest.TestCase):
    def test_distinct_gpus_overlap_but_same_device_and_inference_wait(self):
        with tempfile.TemporaryDirectory() as folder:
            with gpu_lease(folder, device=0):
                with gpu_lease(folder, timeout=1, device=1):
                    for device in (None, 0, 1):
                        with self.subTest(device=device), self.assertRaises(GPUBusy):
                            with gpu_lease(folder, timeout=.05, device=device):
                                self.fail('Conflicting consumer acquired GPU admission')
            with gpu_lease(folder, timeout=1):
                pass

    def test_waiting_inference_precedes_later_extraction(self):
        with tempfile.TemporaryDirectory() as folder:
            order, errors = [], []
            def work(name, device):
                try:
                    with gpu_lease(folder, timeout=3, device=device):
                        order.append(name)
                        time.sleep(.05)
                except Exception as error:
                    errors.append(error)
            with gpu_lease(folder, device=0):
                writer = threading.Thread(target=work, args=('inference', None))
                writer.start()
                deadline = time.monotonic() + 2
                while len(list(Path(folder).glob('*.ticket'))) < 2 and time.monotonic() < deadline:
                    time.sleep(.01)
                reader = threading.Thread(target=work, args=('extraction', 1))
                reader.start()
                time.sleep(.1)
                self.assertEqual(order, [])
            writer.join(4); reader.join(4)
            self.assertEqual(errors, [])
            self.assertEqual(order, ['inference', 'extraction'])

    def test_crashed_shared_ticket_is_removed_and_invalid_devices_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            stale = Path(folder) / '00000000000000000000-dead-shared.ticket'
            stale.write_text('')
            with gpu_lease(folder, device=1):
                self.assertFalse(stale.exists())
            for device in (-1, 64, True, '0'):
                with self.subTest(device=device), self.assertRaises(ValueError):
                    with gpu_lease(folder, device=device):
                        self.fail('Invalid device was admitted')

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
