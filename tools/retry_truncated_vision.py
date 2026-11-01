"""Recover only idle legacy vision jobs that exhausted full-page transcription output."""
import argparse
import json
import os
from pathlib import Path
import psycopg
from psycopg.rows import dict_row


def retry_truncated(connection, receipt=None):
    """Keep prior attempts in a private receipt before enabling bounded regional recovery."""
    with connection.transaction():
        rows = connection.execute("""SELECT * FROM worker_jobs WHERE kind='document_vision'
            AND state IN ('queued','dead') AND last_error ILIKE %s FOR UPDATE SKIP LOCKED""",
            ('%output limit%',)).fetchall()
        eligible = [row for row in rows if not json.loads(row['payload']).get('vision_parts')]
        if receipt is None:
            return {'eligible': len(eligible), 'applied': False}
        with Path(receipt).open('x') as stream:
            os.chmod(receipt, 0o600)
            json.dump({'jobs_before': eligible}, stream)
        for row in eligible:
            payload = json.loads(row['payload'])
            pages = payload['pages'] if 'pages' in payload else [payload['page']]
            payload['vision_parts'] = {str(number): 2 for number in pages}
            connection.execute("""UPDATE worker_jobs SET payload=%s,state='queued',available_at=0,
                attempts=CASE WHEN state='dead' THEN 0 ELSE attempts END,lease_token=NULL,lease_until=NULL
                WHERE id=%s""", (json.dumps(payload), row['id']))
    return {'eligible': len(eligible), 'applied': True}


def main():
    """Preview eligible jobs; applying requires an exclusive private receipt path."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--receipt')
    args = parser.parse_args()
    if args.apply and not args.receipt:
        parser.error('--apply requires --receipt')
    with psycopg.connect(os.environ['DATABASE_URL'], row_factory=dict_row) as connection:
        print(json.dumps(retry_truncated(connection, args.receipt if args.apply else None)))


if __name__ == '__main__':
    main()
