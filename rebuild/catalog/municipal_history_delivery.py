"""Publish closed municipal dossiers from retained official archive and Diário evidence."""

import argparse
import json
from itertools import groupby
from pathlib import Path
import time

from rebuild.events.act_snapshots import _lock
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.institutions.source import canonical, digest
from rebuild.listings.municipal_notice_citation import opening_citation
from rebuild.listings.municipal_parent_links import resolve_retained_run
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_handoff import _body
from rebuild.listings.range_http import MAX_RESPONSE
from .notice_delivery import _current_head, _DryRun, _result, _send


def _printed_citations(pages):
    citations = []
    for page in pages:
        lines = [line.strip() for line in page.splitlines() if line.strip()]
        for start, line in enumerate(lines):
            if line.upper().startswith('CONCURSO PÚBLICO'):
                citation = opening_citation(' - '.join(lines[start:start + 3]))
                if citation:
                    citations.append(citation)
    return citations


def _corroborate(row, bodies, cache):
    if row['attachment_verified']:
        return row['sha256']
    sha = row['edition_pdf']
    if not sha:
        return None
    if sha not in cache:
        raw = _body(bodies, sha, MAX_RESPONSE)
        cache[sha] = _printed_citations(_pdf_text(raw, time.monotonic() + 30, raw_order=True))
    key = {field: row[field] for field in ('issuer_alias', 'number', 'year', 'notice_kind')}
    if cache[sha].count(key) == 1:
        return sha
    return None


def _act(beneficiary, kind, label, day, url, sha, stage=None, references=None):
    # These archive identities use the publication date as the dated source locator.
    key = dict(issuer_id=beneficiary['institution_id'], kind=kind, identifier=label, signed_on=day)
    return dict(identity=key, references=references or [], beneficiary=beneficiary, lifecycle=stage,
                published_on=day, source=dict(url=url, document_digest=sha, proof_id=digest(canonical([key, url, sha]))),
                facts={})


def _batch(rows, city, bodies, cache):
    parent = rows[0]['parent']
    alias, number, year = (rows[0][key] for key in ('issuer_alias', 'number', 'year'))
    serial = f'{number}/{year}'
    if not parent or not parent['closure']:
        return None
    close_day, close_url = parent['closure']
    beneficiary = dict(institution_id='institution:' + digest(canonical(['municipal-gazette', city, alias])), name=alias.upper(),
                       level='municipal', power='executive', jurisdiction_uf=city[:2], jurisdiction_city=city)
    opening = _act(beneficiary, 'edital', serial, parent['published_on'], parent['url'],
                   parent['sha256'], 'edital_published')
    close = _act(beneficiary, 'homologacao', serial, close_day, close_url, parent['sha256'], 'finalized')
    links = []
    for row in rows:
        sha = _corroborate(row, bodies, cache)
        if sha:
            links.append(_act(beneficiary, 'publicacao', row['title'], row['published_on'],
                              row['source_url'], sha, references=[opening['identity']]))
    return (close, opening, *links) if links else None


def _notice_identities(head, announcements):
    stored = (head or {}).get('acts', ())
    by_url = {act['source']['url']: act['identity'] for act in stored}
    used = {act_key(act['identity']) for act in stored}
    for act in announcements:
        url, key = act['source']['url'], act['identity']
        if url in by_url:
            key = by_url[url]
        elif act_key(key) in used:
            # The DOM native ID distinguishes separate postings with the same caption and date.
            suffix = f" (DOM {url.rsplit('/', 1)[-1]})"
            key = {**key, 'identifier': key['identifier'][:200 - len(suffix)].rstrip() + suffix}
        used.add(act_key(key))
        yield {**act, 'identity': key}


def deliver(connection, rows, city, bodies, *, dry_run=False):
    """Queue each dossier as historical from its first emitted revision."""
    cache, outcomes = {}, []
    key = lambda row: (row['issuer_alias'], row['number'], row['year'])
    batches = [_batch(list(group), city, bodies, cache) for _, group in groupby(sorted(rows, key=key), key)]
    try:
        with connection.transaction():
            for batch in filter(None, batches):
                close, opening, *announcements = batch
                for evidence_key in sorted({act_key(act['identity']) for act in batch}):
                    _lock(connection, evidence_key)
                first = publish_first(connection, close, opening)
                contest = first['contest_id']
                notices = _notice_identities(_current_head(connection, contest), announcements)
                links = [_send(connection, act, contest) for act in (opening, *notices)]
                outcomes.append(dict(contest_id=contest, opening=opening['identity']['identifier'],
                                     notices=[act['source']['url'] for act in announcements],
                                     results=[first, *links]))
            return _result(dict(status='published', dossiers=outcomes), dry_run)
    except _DryRun as preview:
        return preview.outcome


def publish_first(connection, close, opening):
    from rebuild.events.act_snapshots import _binding
    from .act_delivery import publish_act

    existing = _binding(connection, act_key(opening['identity']), opening['identity'])
    result = publish_act(connection, close, contest_id=existing)
    if result['status'] not in ('queued', 'replayed'):
        raise ValueError(result.get('reason', 'Historical anchor could not be queued'))
    return result


def main():
    """Replay one retained date range and optionally deliver its verified historical acts."""
    from rebuild.listings.runner import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkpoints', type=Path)
    parser.add_argument('--city', required=True)
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    if len(args.city) != 7 or not args.city.isascii() or not args.city.isdecimal():
        parser.error('Expected one configured municipal IBGE code')
    rows = resolve_retained_run(args.checkpoints, publication_evidence=True)
    with connect() as connection:
        result = deliver(connection, rows, args.city, args.checkpoints.parent.resolve() / 'bodies',
                         dry_run=not args.publish)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
