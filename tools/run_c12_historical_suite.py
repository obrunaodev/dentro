"""Run the independent C12 sample as a labelled retrospective effective-date replay."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import shutil
import sys
import time

from tools.compare_ingestion_coverage import compare, verify_artifacts

ROOT = Path(__file__).resolve().parents[1]
OUT = Path('/out')


def main():
    """Replay every audited case with bounded child processes and retain exact receipts."""
    expected = json.loads((ROOT / 'docs/verification/ingestion-v2-c12-expected.json').read_text())
    verify_artifacts(expected, ROOT)
    cases = json.loads((ROOT / 'docs/verification/ingestion-v2-c12-replay-inputs.json').read_text())
    commands = [(case['id'], ['tools/replay_c12_remaining.py', case['id']], OUT / (case['id'] + '.json')) for case in cases]
    commands.extend([('ifmg-1077-2026', ['tools/replay_c12_ifmg.py'], Path('/tmp/c12-ifmg-stage.json')),
        ('cefet-754-2026', ['tools/replay_c12_excluded.py', 'cefet-754-2026'], OUT / 'cefet-754-2026.json'),
        ('cgu-allocation', ['tools/replay_c12_cgu_allocation.py'], OUT / 'cgu-allocation.json')])
    receipts = []
    for name, arguments, observation in commands:
        started = time.monotonic()
        with (OUT / (name + '.log')).open('w') as log:
            result = subprocess.run([sys.executable, *arguments], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                    timeout=180, check=False)
        receipt = {'case': name, 'exit_code': result.returncode, 'seconds': round(time.monotonic() - started, 3)}
        receipts.append(receipt)
        print(json.dumps(receipt), flush=True)
        if result.returncode:
            raise RuntimeError('Historical child failed: ' + name)
        if observation != OUT / (name + '.json'):
            shutil.copyfile(observation, OUT / (name + '.json'))
    observations = [json.loads((OUT / (name + '.json')).read_text()) for name, _, _ in commands[:-1]]
    allocation = json.loads((OUT / 'cgu-allocation.json').read_text())
    observations.append({'id': 'auto-fad933a23687b5d8310048e9',
        'active': bool(allocation['retrospective_later_knowledge']['active_items']),
        'last_successful_stage': 'authenticated_api', 'api_checked': True,
        'transport_scope': allocation['transport_scope'], 'observation_artifact': 'cgu-allocation.json'})
    observed = {'as_of': expected['as_of'], 'replay_mode': 'retrospective_effective_date',
        'knowledge_as_of': datetime.now(timezone.utc).isoformat(), 'observations_backdated': False, 'cases': observations}
    result = compare(expected, observed)
    (OUT / 'historical-observed.json').write_text(json.dumps(observed, ensure_ascii=False, indent=2))
    (OUT / 'historical-result.json').write_text(json.dumps({**result, 'receipts': receipts}, ensure_ascii=False, indent=2))
    print(json.dumps({'gate': result['gate'], 'verified_cases': len(result['verified_cases'])}), flush=True)
    return 0 if result['gate'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
