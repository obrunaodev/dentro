"""Reopen legacy layout omissions and pair unattempted vision jobs with a private rollback receipt."""
import argparse
from collections import defaultdict
import json
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from app.document_quality import POLICY_VERSION


def vision_pairs(jobs):
    """Pair only unattempted queued pages from the same immutable archive."""
    if not isinstance(jobs, list) or any(not isinstance(job, dict) for job in jobs):
        raise ValueError('Invalid vision job inventory')
    groups = defaultdict(list)
    for job in jobs:
        payload = json.loads(job['payload'])
        if job['state'] != 'queued' or job['attempts'] != 0 or 'pages' in payload:
            continue
        if not isinstance(payload.get('archive_key'), str) or type(payload.get('page')) is not int:
            raise ValueError('Invalid stored vision job payload')
        groups[payload['archive_key']].append((payload['page'], job))
    pairs = []
    for group in groups.values():
        group.sort(key=lambda item: item[0])
        for offset in range(0, len(group) - 1, 2):
            first, second = group[offset:offset + 2]
            if first[0] == second[0]:
                raise ValueError('Duplicate vision page identities')
            pairs.append((first[1], second[1]))
    return pairs


def rebalance(connection, receipt=None):
    """Apply a bounded queue migration only when an explicit receipt path is supplied."""
    with connection.transaction():
        connection.execute("SET LOCAL lock_timeout='5s'")
        jobs = connection.execute("""SELECT * FROM worker_jobs WHERE kind='document_vision'
            AND state='queued' AND attempts=0 AND job_key LIKE %s FOR UPDATE SKIP LOCKED""",
            (f'documentvision:{POLICY_VERSION}:%',)).fetchall()
        legacy = connection.execute("""SELECT d.* FROM extraction_documents d
            WHERE d.status NOT IN ('extracted','scope_excluded') AND EXISTS (
                SELECT 1 FROM document_page_versions v WHERE v.digest=split_part(d.archive_key,'/',2)
                AND v.policy_version=%s AND v.stage='layout'
                AND v.validation::jsonb->>'reason'='numeric_evidence_missing'
                AND COALESCE((v.payload::jsonb->'layout'->>'export_revision')::int,0)<2
                AND NOT EXISTS (SELECT 1 FROM document_page_versions a WHERE a.digest=v.digest
                    AND a.page=v.page AND a.policy_version=v.policy_version
                    AND a.validation::jsonb->>'accepted'='true'))
            FOR UPDATE OF d SKIP LOCKED""", (POLICY_VERSION,)).fetchall()
        catalog = connection.execute("""SELECT j.* FROM worker_jobs j JOIN extraction_documents d ON d.job_key=j.job_key
            WHERE j.kind='extraction' AND j.state='queued' AND d.status NOT IN ('extracted','scope_excluded')
            AND COALESCE(d.document::jsonb->>'historical_research','false')='false'
            AND d.document::jsonb->>'kind'=ANY(%s) FOR UPDATE OF j SKIP LOCKED""",
            (['edital', 'opening', 'authorization', 'amendment', 'later_act'],)).fetchall()
        pairs = vision_pairs(jobs)
        result = {'vision_pairs': len(pairs), 'legacy_documents': len(legacy),
                  'catalog_jobs': len(catalog), 'applied': receipt is not None}
        if receipt is None:
            return result
        with Path(receipt).open('x', encoding='utf-8') as stream:
            os.chmod(receipt, 0o600)
            json.dump({'jobs_before': [job for pair in pairs for job in pair] + catalog, 'documents_before': legacy}, stream)
        for first, second in pairs:
            payload = json.loads(first['payload'])
            payload['pages'] = [payload['page'], json.loads(second['payload'])['page']]
            connection.execute('UPDATE worker_jobs SET payload=%s,available_at=%s WHERE id=%s',
                               (json.dumps(payload), min(first['available_at'], second['available_at']), first['id']))
            connection.execute("UPDATE worker_jobs SET state='cancelled',last_error=%s WHERE id=%s",
                               ('Merged into vision batch ' + first['id'], second['id']))
        if legacy:
            connection.execute("UPDATE extraction_documents SET status='extracted_partial' WHERE archive_key=ANY(%s)",
                               ([row['archive_key'] for row in legacy],))
        if catalog:
            connection.execute("UPDATE worker_jobs SET kind='catalog_extraction',priority=40 WHERE id=ANY(%s)",
                               ([row['id'] for row in catalog],))
        return result


def main():
    """Preview by default; require --apply and --receipt for queue changes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--receipt')
    args = parser.parse_args()
    if args.apply and not args.receipt:
        parser.error('--apply requires an exclusive rollback receipt path')
    with psycopg.connect(os.environ['DATABASE_URL'], row_factory=dict_row) as connection:
        result = rebalance(connection, args.receipt if args.apply else None)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
