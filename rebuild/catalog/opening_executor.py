"""Resolve a named executor from the registry of verified municipal opening referrals."""

import re

from rebuild.events.lifecycle_document_scope import is_opening
from rebuild.core.encoding import canonical, digest
from rebuild.core.urls import source_url


def opening_executor(connection, contest, act):
    """Return the sole verified event for the exact municipal issuer, opening URL and PDF."""
    beneficiary = act['beneficiary']
    if not is_opening(act) or beneficiary['level'] != 'municipal' or act['identity']['issuer_id'] != beneficiary['institution_id']:
        return None
    coordinates = [beneficiary.get(key) for key in ('level', 'power', 'jurisdiction_uf', 'jurisdiction_city')]
    if not all(coordinates):
        return None
    scope = ':'.join(coordinates)
    source = act['source']
    rows = connection.execute("""WITH bindings AS (SELECT url,evidence,evidence_sha256,observed_on,recorded_at
        FROM public.dentro_iaia_official_source_history WHERE scope=%s AND kind='banca'
          AND evidence->>'contest_id'=%s AND evidence->>'opening_url'=%s AND evidence->>'opening_sha256'=%s)
        SELECT DISTINCT ON (evidence->'opening_executor') url,evidence,evidence_sha256 FROM bindings
        WHERE evidence ? 'opening_executor' AND (SELECT count(DISTINCT url) FROM bindings)=1
        ORDER BY evidence->'opening_executor',observed_on DESC,recorded_at DESC,evidence_sha256 DESC LIMIT 2""",
        (scope, contest, source['url'], source['document_digest'])).fetchall()
    if len(rows) != 1:
        return None
    event, proof, checksum = rows[0]
    executor = proof.get('opening_executor')
    if digest(canonical(proof)) != checksum or not isinstance(executor, dict):
        return None
    name, cnpj, root, page = (executor.get(key) for key in ('name', 'cnpj', 'root_url', 'page'))
    if (not isinstance(name, str) or not 1 <= len(name) <= 160 or not name.isprintable() or name.strip() != name
            or not isinstance(cnpj, str) or not re.fullmatch(r'[0-9]{2}\.[0-9]{3}\.[0-9]{3}/[0-9]{4}-[0-9]{2}', cnpj)
            or type(page) is not int or not 1 <= page <= 2000):
        return None
    root_url, event_url = source_url(root), source_url(event)
    if root_url.path != '/' or root_url.query or root_url.netloc != event_url.netloc or event_url.path in ('', '/'):
        return None
    chain = proof.get('official_chain')
    if (not isinstance(chain, list) or len(chain) < 4 or not all(isinstance(row, dict) for row in chain[:3])
            or chain[0] != {'url': source['url'], 'sha256': source['document_digest']}
            or chain[1].get('url') != root or chain[2].get('url') != event
            or not all(isinstance(row.get('sha256'), str) and re.fullmatch(r'[a-f0-9]{64}', row['sha256']) for row in chain[1:3])
            or chain[2]['sha256'] != proof.get('organizer_evidence_sha256')):
        return None
    indexed = connection.execute("""SELECT unit_count FROM public.dentro_iaia_dossier_extraction_document
        WHERE content_digest=%s AND format='pdf' AND state='ready'""", (source['document_digest'],)).fetchone()
    if indexed and page > indexed[0]:
        return None
    return {'name': name, 'event_url': event, 'page': page, 'version': source['document_digest']}
