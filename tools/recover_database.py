"""Repair an isolated database copy with receipts before restoring it into a fresh cluster."""
import argparse
import hashlib
import json
import os
from pathlib import Path

import psycopg

from collectors.authority import compact_authority_evidence
from app.publication_storage import encode_source_record


def require_inline_recovery(connection):
    """Refuse projection rewrites until a storage-aware recovery writer is qualified."""
    columns = connection.execute("""SELECT 1 FROM pg_attribute
        WHERE attrelid='source_observations'::regclass AND attname='payload_storage_version'
            AND NOT attisdropped""").fetchone()
    if columns and connection.execute('SELECT 1 FROM source_observations WHERE payload_storage_version IS NULL OR payload_storage_version<>1 LIMIT 1').fetchone():
        raise ValueError('Referenced observations require storage-aware recovery; no payloads were rewritten')


def replace_observation(connection, damaged_id, replacement_id, receipt, expected_url):
    """Replace an unreadable observation using an earlier duplicate from its original source."""
    if type(damaged_id) is not int or type(replacement_id) is not int or not 0 < replacement_id < damaged_id:
        raise ValueError('Invalid observation recovery identities')
    if not isinstance(expected_url, str) or not expected_url.startswith(('https://', 'http://')):
        raise ValueError('Invalid recovered publication URL')
    require_inline_recovery(connection)
    with connection.transaction():
        source = connection.execute('''SELECT o.run_id,r.source_id FROM source_observations o
            JOIN source_runs r ON r.id=o.run_id WHERE o.id=%s FOR UPDATE OF o''', (damaged_id,)).fetchone()
        previous = connection.execute('''SELECT o.payload,r.source_id FROM source_observations o
            JOIN source_runs r ON r.id=o.run_id WHERE o.id=%s''', (replacement_id,)).fetchone()
        if source is None or previous is None or source[1] != previous[1]:
            raise ValueError('Recovery observations must belong to the same source')
        original = json.loads(previous[0])
        if original.get('url') != expected_url:
            raise ValueError('Replacement does not match the independently recovered URL')
        audit = {'damaged_observation_id': damaged_id, 'replacement_observation_id': replacement_id,
                 'replacement_sha256': hashlib.sha256(previous[0].encode()).hexdigest(),
                 'hash_scope': 'original_inline_payload_bytes',
                 'source_id': source[1], 'url': original['url'],
                 'meaning': 'Earlier readable observation of the same publication; damaged bytes retained in physical backup.'}
        with Path(receipt).open('x') as stream:
            os.chmod(receipt, 0o600); json.dump(audit, stream)
        recovered = {**compact_authority_evidence(original), 'database_recovery': audit}
        connection.execute('UPDATE source_observations SET payload=%s WHERE id=%s',
                           (encode_source_record(recovered), damaged_id))
    return audit


def compact_observations(connection, receipt, after_id=0):
    """Compact exact authority duplicates in bounded transactions, retaining an audit receipt."""
    if type(after_id) is not int or after_id < 0:
        raise ValueError('Invalid recovery cursor')
    require_inline_recovery(connection)
    changed, saved, cursor = 0, 0, after_id
    with Path(receipt).open('x') as stream:
        os.chmod(receipt, 0o600)
        while True:
            rows = connection.execute('''SELECT id FROM source_observations WHERE id>%s
                ORDER BY id LIMIT 100''', (cursor,)).fetchall()
            if not rows:
                break
            for (identity,) in rows:
                with connection.transaction():
                    raw = connection.execute('SELECT payload FROM source_observations WHERE id=%s', (identity,)).fetchone()[0]
                    original = json.loads(raw)
                    compact = compact_authority_evidence(original)
                    if compact != original:
                        # Recovery preserves existing readable records; the new-ingestion
                        # size policy must not discard legitimate historical PDF text.
                        encoded = json.dumps(compact, ensure_ascii=False, allow_nan=False)
                        stream.write(json.dumps({'id': identity, 'hash_scope': 'original_inline_payload_bytes',
                            'old_sha256': hashlib.sha256(raw.encode()).hexdigest(),
                            'new_sha256': hashlib.sha256(encoded.encode()).hexdigest(),
                            'old_bytes': len(raw.encode()), 'new_bytes': len(encoded.encode())}) + '\n')
                        stream.flush()
                        connection.execute('UPDATE source_observations SET payload=%s WHERE id=%s', (encoded, identity))
                        changed += 1; saved += len(raw.encode()) - len(encoded.encode())
                cursor = identity
            if cursor % 5000 < 100 or len(rows) < 100:
                print(json.dumps({'scanned_through': cursor,'changed': changed,'saved_bytes': saved}), flush=True)
    return {'changed': changed, 'saved_bytes': saved}


def main():
    """Require an explicit recovery-copy host so these operations cannot target production silently."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-host', required=True)
    parser.add_argument('--receipt', required=True)
    actions = parser.add_subparsers(dest='action', required=True)
    replacement = actions.add_parser('replace-observation')
    replacement.add_argument('--damaged-id', type=int, required=True)
    replacement.add_argument('--replacement-id', type=int, required=True)
    replacement.add_argument('--expected-url', required=True)
    compaction = actions.add_parser('compact')
    compaction.add_argument('--after-id', type=int, default=0)
    args = parser.parse_args()
    with psycopg.connect(os.environ['DATABASE_URL'], autocommit=True) as connection:
        if connection.info.host != args.expected_host or 'recovery' not in connection.info.host:
            raise ValueError('Refusing mutation outside the explicitly selected recovery copy')
        result = (replace_observation(connection, args.damaged_id, args.replacement_id, args.receipt, args.expected_url)
                  if args.action == 'replace-observation' else compact_observations(connection, args.receipt, args.after_id))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
