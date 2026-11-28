"""Resolve signed legacy proof bundles to their separately authenticated original bytes."""

import re

from rebuild.core.encoding import canonical, digest
from rebuild.core.urls import source_url


_JOBS = 'public.dentro_iaia_original_acquisition'
_COMPONENTS = 'public.dentro_iaia_original_component'


def components(signed, proof):
    """Verify the legacy writer's proof hash, signed article identity and exact source receipts."""
    if digest(canonical(proof)) != signed['proof_id']:
        raise ValueError('Legacy proof identity differs from signed act')
    evidence, first = proof['evidence'], proof['first_page_digest']
    article, event, opening = evidence['receipts']
    if (not re.fullmatch('[a-f0-9]{64}', first)
            or evidence['document_digest'] != signed['document_digest']
            or digest(canonical([first,article['sha256']])) != signed['document_digest']
            or article['url'] != signed['url'] or event['url'] != evidence['registration_source']):
        raise ValueError('Legacy composite does not bind the exact signed article')
    items = []
    for receipt, media, kind in ((article,'text/html','gazette_article'),(event,'application/json',None),
                                 (opening,'application/pdf','opening_pdf')):
        url, checksum = receipt['url'], receipt['sha256']
        source_url(url)
        entry = proof['artifacts'].get(checksum)
        if (not re.fullmatch('[a-f0-9]{64}',checksum) or not isinstance(entry, list) or len(entry)!=2
                or entry[0] != ('pdf' if kind=='opening_pdf' else 'retained')
                or type(entry[1]) is not int or entry[1]<=0
                or receipt['content_type']!=media or receipt['requested_url']!=url
                or receipt['hops']!=[{'url':url,'status':200}]):
            raise ValueError('Legacy opening lacks an exact authenticated component')
        if kind:
            items.append((kind,url,checksum))
    return items


def record(connection, contest, sequence, signed, proof):
    """Persist verified original relationships without assigning file bytes to a proof digest."""
    rows = components(signed, proof)
    key = (contest, signed['url'], signed['document_digest'])
    for role, url, checksum in rows:
        connection.execute(f"""INSERT INTO {_JOBS} (contest_id,source_url,content_digest,sequence)
            VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (contest,url,checksum,sequence))
        connection.execute(f"""INSERT INTO {_COMPONENTS} VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT DO NOTHING""", (*key, signed['proof_id'],role,url,checksum))
    connection.execute(f"""UPDATE {_JOBS} SET state='composite',issue=NULL WHERE
        (contest_id,source_url,content_digest)=(%s,%s,%s)""", key)


def reconcile(connection):
    """Discover one previously queued bundle from its matching signed snapshot and recovery receipt."""
    with connection.transaction():
        row = connection.execute(f"""SELECT j.contest_id,j.sequence,act->'source',r.proof FROM
            public.dentro_iaia_legacy_edition_recovery r
            JOIN {_JOBS} j ON j.content_digest=r.proof->'evidence'->>'document_digest'
            JOIN public.dentro_iaia_official_act_outbox o ON (o.contest_id,o.sequence)=(j.contest_id,j.sequence)
            JOIN public.dentro_iaia_official_act_snapshot s ON (s.contest_id,s.revision)=(o.contest_id,o.revision)
            CROSS JOIN LATERAL jsonb_array_elements(s.snapshot->'acts') act
            WHERE j.state IN ('pending','held') AND j.issue IS DISTINCT FROM 'Invalid legacy original proof'
            AND act->'source'->>'proof_id'=r.proof_digest AND act->'source'->>'url'=j.source_url
            AND act->'source'->>'document_digest'=j.content_digest ORDER BY j.sequence LIMIT 1 FOR UPDATE OF j""").fetchone()
        if row:
            contest,sequence,signed,proof = row
            try:
                record(connection, contest, sequence, signed, proof)
            except (KeyError, TypeError, ValueError):
                connection.execute(f"""UPDATE {_JOBS} SET state='held',issue='Invalid legacy original proof'
                    WHERE (contest_id,source_url,content_digest)=(%s,%s,%s)""",
                    (contest,signed['url'],signed['document_digest']))
