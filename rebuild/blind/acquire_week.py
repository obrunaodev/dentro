"""Replay a finite, provenance-preserving public acquisition plan or verify its sealed evidence."""
import argparse
import datetime
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
from urllib.parse import urlsplit
from rebuild.blind.protocol import TOKEN_URL, needs_portal_token


def validate_plan(plan):
    if not isinstance(plan, list) or not 1 <= len(plan) <= 600:
        raise ValueError('Replay plan must contain 1–600 requests')
    for row in plan:
        if not isinstance(row, dict) or not {'source_id', 'url', 'parent'} <= row.keys():
            raise ValueError('Each request requires source_id, url and parent')
        url = urlsplit(row['url'])
        if url.scheme != 'https' or not url.hostname or url.username or url.password:
            raise ValueError('Only public HTTPS URLs without credentials are allowed')
        if row.get('method', 'GET') not in ('GET', 'POST'):
            raise ValueError('Unsupported request method')
        if row.get('method') == 'POST' and row['url'] != TOKEN_URL:
            raise ValueError('POST is limited to the reviewed anonymous portal-token exchange')
    return plan


def fetch(row, token=None):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'response'
        command = ['curl', '--compressed', '--http1.1', '-L', '--max-redirs', '5',
                   '--max-time', '25', '--max-filesize', '50000000', '-sS', '-A',
                   'Mozilla/5.0', '-o', str(path), '-w', '%{http_code}\n%{url_effective}\n%{content_type}']
        if row.get('method') == 'POST':
            command.extend(['-H', 'Content-Type: application/json', '-d', '{}'])
        if token and needs_portal_token(row['url']):
            command.extend(['-H', 'Authorization: Bearer ' + token])
        result = subprocess.run(command + [row['url']], capture_output=True, text=True)
        data = path.read_bytes() if path.exists() else b''
        fields = result.stdout.splitlines()
        record = dict(row, at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                      status=int(fields[0]) if fields and fields[0].isdigit() else 0,
                      final_url=fields[1] if len(fields) > 1 else row['url'],
                      type=fields[2] if len(fields) > 2 else '', bytes=len(data),
                      sha256=hashlib.sha256(data).hexdigest(), curl_exit=result.returncode,
                      error=result.stderr or None)
        return record, data


def replay(plan, output):
    output.mkdir(parents=True, exist_ok=False)
    (output / 'blobs').mkdir()
    token = None
    with (output / 'requests.jsonl').open('w') as log:
        for row in validate_plan(plan):
            record, data = fetch(row, token)
            if row.get('method') == 'POST':
                if record['status'] == 200:
                    parsed = json.loads(data)
                    if not isinstance(parsed.get('dados'), str):
                        raise ValueError('Anonymous portal token response changed')
                    token = parsed['dados']
                record['primary_evidence_saved'] = False
                record['reason'] = 'Anonymous session token deliberately omitted'
            else:
                relative = 'blobs/' + record['sha256']
                (output / relative).write_bytes(data)
                record.update(stored_path=relative, primary_evidence_saved=True)
            log.write(json.dumps(record, ensure_ascii=False) + '\n')
            log.flush()
    print('Replay completed; extraction and review are separate from network replay.')


def verify(directory):
    freeze = json.loads((directory / 'freeze.json').read_text())
    for entry in freeze['files']:
        data = (directory / entry['path']).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise ValueError('Digest mismatch: ' + entry['path'])
    records = [json.loads(line) for line in (directory / 'requests.jsonl').read_text().splitlines()]
    for record in records:
        if record.get('stored_path'):
            data = gzip.decompress((directory / record['stored_path']).read_bytes())
            if hashlib.sha256(data).hexdigest() != record['sha256'] or len(data) != record['bytes']:
                raise ValueError('Response evidence mismatch: ' + record['url'])
    print(f"Verified {len(freeze['files'])} files and {len(records)} request records.")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', type=Path)
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--output', type=Path)
    arguments = parser.parse_args()
    if arguments.verify:
        verify(arguments.verify)
    elif arguments.plan and arguments.output:
        replay(json.loads(arguments.plan.read_text()), arguments.output)
    else:
        parser.error('Use --verify DIRECTORY or --plan FILE --output NEW_DIRECTORY')
