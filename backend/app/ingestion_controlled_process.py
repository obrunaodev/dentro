"""Run existing extraction commands under a separate database-aware CPU watchdog."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

from .ingestion_admission_pool import renew_turn
from .ingestion_storage import encode
from .ingestion_supervisor import execution_locator
from .job_queue import JobQueue
from .pdf_text import ExtractionError


def controlled_receipt_directory():
    """Locate the shared private receipts used by controlled CPU workers."""
    return Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'ingestion-turns'


def run_controlled_process(repo, job, turn, command, receipt_directory=None):
    """Keep the worker responsive while an independent supervisor owns and terminates CPU children."""
    if (not isinstance(turn, dict) or turn.get('admitted') is not True or not isinstance(command, list)
            or not command or any(not isinstance(part, str) or not part for part in command)):
        raise ValueError('Controlled execution requires an admitted turn and explicit command')
    directory = controlled_receipt_directory() if receipt_directory is None else Path(receipt_directory)
    owner_read, owner_write = os.pipe()
    stopping = threading.Event()
    process = subprocess.Popen([sys.executable, '-m', 'app.ingestion_supervisor'], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True, pass_fds=(owner_read,))
    os.close(owner_read)
    request = {'database': execution_locator(repo), 'job': job, 'turn': turn, 'command': command,
               'liveness_fd': owner_read, 'receipt_directory': str(directory)}
    heartbeat = threading.Thread(target=_renew, args=(repo, job, turn, stopping, owner_write), daemon=True)
    heartbeat.start()
    try:
        # The DB locator may contain credentials; it exists only in this private pipe.
        output, _ = process.communicate(encode(request).encode(), timeout=turn['payload']['policy']['batch_seconds'] + 30)
        if process.returncode != 0:
            raise ExtractionError('Controlled CPU supervisor failed; retain its slot until exit evidence is recovered')
        result = json.loads(output)
        if (not isinstance(result, dict) or not isinstance(result.get('output'), str)
                or result.get('receipt', {}).get('turn_id') != turn['id'] or result['receipt'].get('confirmed_exit') is not True):
            raise ExtractionError('Controlled CPU process returned no verified exit receipt')
        return result
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        # Closing liveness stops the child; never kill only its independent watchdog.
        raise ExtractionError('Controlled CPU execution was interrupted; its physical slot remains fenced') from error
    finally:
        stopping.set()
        heartbeat.join(timeout=5)
        os.close(owner_write)


def _renew(repo, job, turn, stopping, liveness):
    queue = JobQueue(repo)
    while not stopping.wait(2):
        try:
            queue.renew(job, turn['payload']['policy']['batch_seconds'] + 30)
            renew_turn(repo, job, turn['id'])
        except Exception:
            # A failed database boundary cannot renew physical ownership on the worker's word.
            try:
                os.write(liveness, b'x')
            except OSError:
                pass
            return
