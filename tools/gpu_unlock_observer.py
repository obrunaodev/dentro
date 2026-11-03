"""Record bounded GPU telemetry and kernel GPU errors without running CUDA workloads."""
import argparse
import csv
from datetime import datetime, timezone
import io
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import subprocess
import time

FIELDS = ('index', 'uuid', 'pci.bus_id', 'utilization.gpu', 'utilization.memory',
          'temperature.gpu', 'temperature.memory', 'fan.speed', 'power.draw',
          'power.limit', 'clocks.current.graphics', 'clocks.current.memory',
          'memory.used', 'memory.total', 'pstate', 'clocks_event_reasons.active')
KERNEL_MARKERS = ('gpu_unlock', 'NVRM: Xid', 'RmInitAdapter', 'fallen off the bus')


def decode_metrics(output):
    """Validate NVIDIA CSV rows while retaining explicit unsupported sensor values."""
    if not isinstance(output, str):
        raise ValueError('NVIDIA telemetry must be text')
    rows = list(csv.reader(io.StringIO(output)))
    if not rows or any(len(row) != len(FIELDS) for row in rows):
        raise ValueError('Unexpected NVIDIA telemetry columns')
    return [dict(zip(FIELDS, (value.strip() for value in row))) for row in rows]


def decode_kernel(output):
    """Keep GPU-specific kernel messages and the journal cursor for the following poll."""
    if not isinstance(output, str):
        raise ValueError('Journal output must be text')
    events, cursor = [], None
    for line in output.splitlines():
        if line.startswith('-- cursor: '):
            cursor = line.removeprefix('-- cursor: ')
        elif line:
            entry = json.loads(line)
            message = entry['MESSAGE']
            if isinstance(message, str) and any(marker in message for marker in KERNEL_MARKERS):
                events.append({'message': message, 'boot_id': entry['_BOOT_ID'],
                               'journal_timestamp_us': entry['__REALTIME_TIMESTAMP']})
    return events, cursor


def collect(cursor):
    """Read GPU metrics and new kernel events through bounded read-only commands."""
    if cursor is not None and not isinstance(cursor, str):
        raise ValueError('Journal cursor must be text or absent')
    metrics = subprocess.check_output(['nvidia-smi', '--query-gpu=' + ','.join(FIELDS),
                                       '--format=csv,noheader,nounits'], text=True, timeout=20)
    command = ['journalctl', '-k', '-b', '--no-pager', '-o', 'json', '--show-cursor']
    if cursor is not None:
        command += ['--after-cursor', cursor]
    journal = subprocess.check_output(command, text=True, timeout=20)
    events, following = decode_kernel(journal)
    return {'time': datetime.now(timezone.utc).isoformat(), 'gpus': decode_metrics(metrics),
            'kernel_events': events}, following


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', required=True, type=Path)
    parser.add_argument('--interval', type=int, default=30)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    if not args.directory.is_absolute() or not args.directory.is_dir() or args.interval < 10:
        parser.error('Use an existing absolute log directory and interval >= 10 seconds')
    logger = logging.getLogger('gpu-unlock-observer')
    logger.setLevel(logging.INFO)
    logger.addHandler(RotatingFileHandler(args.directory / 'metrics.jsonl', maxBytes=5 * 1024 * 1024, backupCount=4))
    cursor = None
    while True:
        try:
            report, following = collect(cursor)
            logger.info(json.dumps(report))
            if following is not None:
                cursor = following
            for event in report['kernel_events']:
                print(json.dumps(event), flush=True)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
            logger.error(json.dumps({'time': datetime.now(timezone.utc).isoformat(), 'collection_error': str(error)}))
            if args.once:
                raise
        if args.once:
            break
        time.sleep(args.interval)


if __name__ == '__main__':
    main()
