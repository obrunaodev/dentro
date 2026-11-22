"""Schedule evidence-backed advice separately from official route verification."""
import argparse
import json
from pathlib import Path
import sys
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from rebuild.institutions.source import digest
from rebuild.listings.runner import connect
from rebuild.listings.source_recheck_advice import advise

TABLE = 'public.dentro_iaia_source_recheck_advice'


def enqueue(connection):
    """Schedule one daily review per missing route with retained evidence."""
    return connection.execute(f"""INSERT INTO {TABLE}
            (scope,kind,observation_day,reference_url,evidence_sha256)
            SELECT q.scope,q.kind,(clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date,
                h.evidence->>'root',h.evidence->>'root_sha256'
            FROM public.dentro_iaia_official_source_discovery q
            JOIN LATERAL (
                SELECT evidence FROM public.dentro_iaia_official_source_history h
                WHERE h.scope=q.scope AND h.evidence->>'root_sha256' ~ '^[a-f0-9]{{64}}$'
                    AND h.evidence->>'root' LIKE 'https://%%'
                ORDER BY observed_on DESC, recorded_at DESC, evidence_sha256 DESC LIMIT 1
            ) h ON true
            WHERE q.state='pending' AND NOT EXISTS (
                SELECT 1 FROM {TABLE} j WHERE (j.scope,j.kind)=(q.scope,q.kind)
                  AND j.observation_day=(clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date)
            ORDER BY q.scope,q.kind LIMIT 32 ON CONFLICT DO NOTHING""").rowcount


def claim(connection):
    """Lease one prior queued proposal without holding a lock during inference."""
    with connection.transaction():
        token = uuid4()
        row = connection.execute(f"""WITH due AS (
            SELECT j.scope,j.kind,j.observation_day FROM {TABLE} j
            JOIN public.dentro_iaia_official_source_discovery q USING (scope,kind)
            WHERE q.state='pending' AND j.result IS NULL AND j.attempts<3
                AND j.available_at<=clock_timestamp()
                AND j.observation_day=(clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date
            ORDER BY j.available_at,j.scope,j.kind FOR UPDATE OF j SKIP LOCKED LIMIT 1
        ) UPDATE {TABLE} j SET lease=%s,attempts=j.attempts+1,
            available_at=clock_timestamp()+interval '10 minutes'
        FROM due WHERE (j.scope,j.kind,j.observation_day)=(due.scope,due.kind,due.observation_day)
        RETURNING j.reference_url,j.kind,j.evidence_sha256""",(token,)).fetchone()
    if row is None:
        return None
    return dict(zip(('reference_url','kind','evidence_sha256','lease'),(*row,str(token))))


def settle(connection, work, job, selection):
    """Replay a model's selection against the exact evidence before storing a proposal."""
    with connection.transaction():
        row = connection.execute(f"""SELECT reference_url,kind,evidence_sha256 FROM {TABLE}
            WHERE lease=%s AND available_at>clock_timestamp()""",(job,)).fetchone()
        if row is None:
            return False
        url,kind,checksum = row
        result = None
        if selection is not None:
            raw = evidence(work,checksum)
            result = Jsonb(advise(url,raw,kind,lambda *_: selection))
        return connection.execute(f"""UPDATE {TABLE} j SET lease=NULL,result=%s,
            available_at=clock_timestamp()+interval '10 minutes' WHERE lease=%s
            AND available_at>clock_timestamp() AND EXISTS (
                SELECT 1 FROM public.dentro_iaia_official_source_discovery q
                WHERE q.scope=j.scope AND q.kind=j.kind AND q.state='pending')""",
            (result,job)).rowcount == 1


def evidence(work, checksum):
    """Read only a regular bounded retained response with a matching digest."""
    path = work/checksum
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 3*1024*1024:
        raise ValueError('Retained source evidence unavailable')
    raw = path.read_bytes()
    if digest(raw) != checksum:
        raise ValueError('Retained source evidence changed')
    return raw


def main():
    """Claim advice work or record a model selection received on stdin."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('enqueue','claim','settle'))
    parser.add_argument('--work',type=Path,required=True)
    args = parser.parse_args()
    with connect() as connection:
        if args.command == 'enqueue':
            print(json.dumps({'queued':enqueue(connection)}))
        elif args.command == 'claim':
            job = claim(connection)
            if job is not None:
                raw = evidence(args.work,job['evidence_sha256'])
                job.update(html=raw.decode('utf-8'),task='source_recheck')
            print(json.dumps(job))
        else:
            receipt = json.loads(sys.stdin.buffer.read(8192))
            print(json.dumps(settle(connection,args.work,UUID(receipt['lease']),receipt['selection'])))


if __name__ == '__main__':
    main()
