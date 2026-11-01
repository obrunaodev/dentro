"""Coordinate cooperative GPU consumers through a shared, crash-safe FIFO lock."""
import fcntl
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


class GPUBusy(TimeoutError):
    """Report that queued GPU work did not acquire capacity before its deadline."""


@contextmanager
def _queue_guard(folder):
    with (folder / 'queue.lock').open('a+b') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def _first_ticket(folder, own, shared=False):
    with _queue_guard(folder):
        for path in sorted(folder.glob('*.ticket')):
            if path == own:
                return True
            try:
                with path.open('rb') as stream:
                    try:
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        if shared and path.name.endswith('-shared.ticket'):
                            continue
                        return False
                    # A dead process leaves a filename, but cannot retain its kernel lock.
                    path.unlink(missing_ok=True)
            except FileNotFoundError:
                continue
    return False


@contextmanager
def gpu_lease(root, timeout=600, device=None):
    """Lease one GPU concurrently, or all GPUs exclusively, with FIFO writer admission."""
    if not isinstance(root, str) or not root or not isinstance(timeout, (int, float)) or not 0 < timeout <= 3600:
        raise ValueError('Invalid GPU admission settings')
    if device is not None and (type(device) is not int or not 0 <= device <= 63):
        raise ValueError('Invalid physical GPU index')
    folder = Path(root)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    shared = device is not None
    suffix = '-shared' if shared else ''
    ticket = folder / f'{time.monotonic_ns():020d}-{uuid.uuid4().hex}{suffix}.ticket'
    deadline = time.monotonic() + timeout
    with _queue_guard(folder):
        if len(list(folder.glob('*.ticket'))) >= 64:
            raise GPUBusy('A fila de GPU atingiu o limite de trabalhos pendentes.')
        waiting = ticket.open('xb')
        fcntl.flock(waiting, fcntl.LOCK_EX)
    with waiting, (folder / 'gpu.lock').open('a+b') as lock, (
            folder / (f'gpu-{device}.lock' if shared else 'exclusive.lock')).open('a+b') as device_lock:
        acquired = False
        try:
            while not acquired:
                if _first_ticket(folder, ticket, shared):
                    try:
                        fcntl.flock(lock, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
                        try:
                            fcntl.flock(device_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            fcntl.flock(lock, fcntl.LOCK_UN)
                            raise
                        acquired = True
                    except BlockingIOError:
                        pass
                if acquired:
                    break
                if time.monotonic() >= deadline:
                    raise GPUBusy('GPU ocupada por outro trabalho; a solicitação aguardou na fila.')
                time.sleep(.1)
            yield
        finally:
            if acquired:
                fcntl.flock(device_lock, fcntl.LOCK_UN)
                fcntl.flock(lock, fcntl.LOCK_UN)
            ticket.unlink(missing_ok=True)
