"""Compare sealed user-owned row groups before and after the candidate upgrade."""
import hashlib
import json
from pathlib import Path

ROOT = Path('/task')
EXPECTED = '7703332848834527266'


def compare(before, after):
    if any(item.get('scope') != 'private_user_owned_rows_only' or not item.get('complete') or
           item.get('system_identifier') != EXPECTED for item in (before, after)):
        raise ValueError('Complete identity-bound private-state receipts are required')
    if before.get('manifest_sha256') != after.get('manifest_sha256'):
        raise ValueError('Private-state manifest identity differs')
    old, new = before['private_state'], after['private_state']
    differences = sorted(name for name in set(old) | set(new) if old.get(name) != new.get(name))
    return {'matched': not differences, 'groups': len(old), 'differences': differences}


def main():
    before_path, after_path = ROOT/'private-before.json', ROOT/'private-after.json'
    before, after = (json.loads(path.read_text()) for path in (before_path, after_path))
    result = compare(before, after)
    result['before_sha256'] = hashlib.sha256(before_path.read_bytes()).hexdigest()
    result['after_sha256'] = hashlib.sha256(after_path.read_bytes()).hexdigest()
    with (ROOT/'resume3-private-comparison.json').open('x') as output:
        json.dump(result, output, indent=2, sort_keys=True)
        output.write('\n')
    print(json.dumps(result), flush=True)
    if not result['matched']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
