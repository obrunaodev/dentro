"""Publish reviewed parent and child acts from bounded retained official documents."""

import argparse
from datetime import date
from html import unescape
import json
from pathlib import Path
import re
import time

from rebuild.blind.handoff_html import normalized
from rebuild.events.act_snapshots import _lock
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_gazettes import _bh_summary, pdf_from_edition
from rebuild.listings.range_http import MAX_RESPONSE

from .act_delivery import publish_act
from .notice_delivery import _DryRun, _Held, _result, _send
from .notice_handoff_links import _read_artifact


def _artifact(base, relative, digest_value=None, limit=MAX_RESPONSE):
    file = (base / relative).resolve()
    if not file.is_relative_to(base):
        raise ValueError('Evidence artifact falls outside its review directory')
    raw = _read_artifact(file, limit)
    if digest_value is not None and digest(raw) != digest_value:
        raise ValueError('Reviewed evidence digest differs')
    return raw


def _object(base, relative):
    return json.loads(_artifact(base, relative, limit=3 * 1024 * 1024))


def _municipal_text(base, source, raw):
    data = json.loads(raw)
    act = data['data']
    day = _object(base, source['date_listing'])
    summary = _artifact(base, source['issue_summary'], limit=3 * 1024 * 1024)
    if data['success'] is not True or day['success'] is not True:
        raise ValueError('Municipal DOM response is unverified')
    issue, = [edition for edition in day['data'] if edition['id'] == act['edicao_id']
              and edition['dt_publicacao'] == source['published_on']]
    api = 'https://api-dom.pbh.gov.br/api/v1'
    root = 'https://dom-web.pbh.gov.br/'
    rows = _bh_summary(summary, {'id':issue['id'], 'date':issue['dt_publicacao'],
                                'url':f'{api}/edicoes/{issue["id"]}/sumario'}, root, api)
    row, = [row for row in rows if row['url'] == source['url'] and row['publication_id'] == str(act['id'])]
    if row['title'] != act['titulo_ato'] or row['issuer'] != act['orgao']['nome_orgao']:
        raise ValueError('Municipal act body differs from its dated edition summary')
    return unescape(re.sub(r'<[^>]+>', ' ', act['conteudo_html']))


def _reviewed_text(base, source):
    raw = _artifact(base, source['file'], source['sha256'])
    if source['format'] == 'dom-act':
        return normalized(_municipal_text(base, source, raw))
    medium = source['format']
    if medium not in ('pdf', 'mg-edition'):
        raise ValueError('Unsupported reviewed document format')
    if medium == 'mg-edition':
        edition = source['edition']
        if source['url'] != edition['url'] or source['published_on'] != edition['date']:
            raise ValueError('Reviewed amendment differs from the retained gazette edition')
        raw = pdf_from_edition(raw, edition)
    pages = _pdf_text(raw, time.monotonic() + 40)
    chosen = source['pages']
    if (not isinstance(chosen, list) or not 1 <= len(chosen) <= 8
            or any(type(i) is not int or not 1 <= i <= len(pages) for i in chosen)
            or len(set(chosen)) != len(chosen)):
        raise ValueError('Reviewed evidence requires distinct valid physical pages')
    return normalized('\n'.join(pages[i - 1] for i in chosen))


def _verify(source, text, shared):
    for phrase in [*source['passages'], *shared]:
        phrase = normalized(phrase)
        if not phrase or not re.search(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', text):
            raise ValueError(f'Reviewed publication passage missing from {source["file"]}: {phrase}')


def _act(spec, source, beneficiary, shared, references):
    signed, published = (date.fromisoformat(source[field]) for field in ('signed_on', 'published_on'))
    if signed > published:
        raise ValueError('An act cannot precede its signature')
    key = dict(issuer_id=beneficiary['institution_id'], kind=source['kind'],
               identifier=source['identifier'], signed_on=signed.isoformat())
    proof = digest(canonical([spec['beneficiary'], source, shared]))
    return dict(identity=key, references=references, beneficiary=beneficiary, lifecycle=source['lifecycle'],
                published_on=published.isoformat(), source=dict(url=source['url'], document_digest=source['sha256'],
                                                               proof_id=proof), facts=source['facts'])


def prepare(spec, base):
    """Replay exact citation and scope evidence for a reviewed two-act batch."""
    shared = spec['shared_passages']
    if not isinstance(shared, list) or len(shared) < 2:
        raise ValueError('Exact identity and shared scope passages required')
    parent, child = spec['parent'], spec['child']
    if parent['url'] == child['url'] or parent['published_on'] >= child['published_on']:
        raise ValueError('The parent must be a distinct, earlier official publication')
    for source in (parent, child):
        _verify(source, _reviewed_text(base, source), shared)
    beneficiary = spec['beneficiary']
    issuer_id = 'institution:' + digest(canonical([spec['authority'], normalized(beneficiary['name'])]))
    beneficiary = {**beneficiary, 'institution_id':issuer_id}
    opening = _act(spec, parent, beneficiary, shared, [])
    return opening, _act(spec, child, beneficiary, shared, [opening['identity']])


def deliver(connection, parent, child, *, dry_run=False):
    """Publish the parent and its exact child atomically through the signed outbox."""
    try:
        with connection.transaction():
            for key in sorted(act_key(act['identity']) for act in (parent, child)):
                _lock(connection, key)
            opening = publish_act(connection, parent)
            if opening['status'] not in ('queued','replayed'):
                raise _Held(opening['reason'])
            contest = opening['contest_id']
            return _result(dict(status='published', contest_id=contest, parent=opening,
                                child=_send(connection, child, contest)), dry_run)
    except _DryRun as preview:
        return preview.outcome


def main():
    """Verify one reviewed pair before any database mutation."""
    from rebuild.listings.runner import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--review', required=True, type=Path)
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    base = args.review.parent.resolve()
    spec = _object(base, args.review.name)
    with connect() as connection:
        result = deliver(connection, *prepare(spec, base), dry_run=not args.publish)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
