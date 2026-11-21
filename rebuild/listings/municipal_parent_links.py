"""Match gazette citations to exact opening identities in retained municipal archives."""

import re
from datetime import date

from rebuild.blind.handoff_html import normalized
from .range_archive import read_archive_html
from .range_handoff import _body
from .range_http import MAX_RESPONSE, Response
from .range_pbh_recruitment import DOM_ACT, HOME, _attachment_rows, _attachments, _children, _detail_date, _stamp, _text


_OPENING = re.compile(
    r'(?:(?P<before>[a-z][a-z0-9]{1,15})\s*[-–—]\s*)?'
    r'edital\s+(?:(?P<after>[a-z][a-z0-9]{1,15})\s+)?'
    r'(?:n[º°o.]?\s*)?0*(?P<number>[1-9]\d{0,5})\s*/\s*(?P<year>20\d{2})(?:\s*[-–—].*)?'
)


def _identity(title):
    matched = _OPENING.fullmatch(normalized(title))
    if matched is None:
        return None
    before, after, number, year = matched.groups()
    if bool(before) == bool(after):
        return None
    return before or after, int(number), int(year)


def _closure(reader, status, window):
    if status != 'Homologado':
        return None
    matches = set()
    for cells in _attachment_rows(reader):
        if len(cells) != 4 or normalized(_text(cells[0])) != 'homologacao':
            continue
        day = _stamp(_text(cells[-1]))
        for anchor in _children(reader, 'a[href]', cells[1]):
            if DOM_ACT.fullmatch(url := anchor['attrs']['href']) and window[0] <= day <= window[1]:
                matches.add((day.isoformat(), url))
    return next(iter(matches)) if len(matches) == 1 else None


def _openings(archive, bodies, window):
    for page in archive['pages']:
        url = page['url']
        if not url.startswith(HOME):
            raise ValueError('Municipal archive page must use the official publisher')
        raw = _body(bodies, page['sha256'], MAX_RESPONSE)
        response = Response(url, raw, 200, {})
        reader = read_archive_html(response)
        identities = {key for node in _children(reader, 'h2') if (key := _identity(_text(node)))}
        if len(identities) != 1:
            continue
        fields, published = _detail_date(reader, archive['modality'])
        if published.isoformat() != page['publication_date']:
            raise ValueError('Municipal opening publication date differs from checkpoint')
        _, _, _, attachments = _attachments(reader, response, archive['modality'], page['issuer_route'], window)
        status = next((field.partition(':')[2].strip() for field in fields if field.startswith('SITUAÇÃO:')), None)
        yield identities.pop(), {
            'url': url, 'published_on': published.isoformat(), 'sha256': page['sha256'],
            'status': status, 'closure': _closure(reader, status, (published, window[1])),
        }, {(row['date'], attachment) for row in attachments for attachment in row['attachment_urls']}


def resolve_municipal_parents(citations, archives, bodies, window):
    """Resolve unique opening identities and independently mark exact dated cross-links."""
    index = {}
    dates = tuple(map(date.fromisoformat, window))
    for archive in archives:
        if archive['kind'] == 'pbh-recruitment' and archive['modality'] == 'Concurso Público':
            for key, evidence, links in _openings(archive, bodies.resolve(), dates):
                index.setdefault(key, {})[(evidence['url'], evidence['sha256'])] = (evidence, links)
    results = []
    for citation in citations:
        key = tuple(citation[key] for key in ('issuer_alias', 'number', 'year'))
        ref = citation['published_on'], citation['source_url']
        candidates = index.get(key, {})
        if not DOM_ACT.fullmatch(ref[1]) or not window[0] <= ref[0] <= window[1] or len(candidates) != 1:
            results.append({**citation, 'parent': None, 'attachment_verified': False})
            continue
        (parent, links), = candidates.values()
        results.append({**citation, 'parent': parent if parent['published_on'] <= ref[0] else None,
                        'attachment_verified': ref in links and parent['published_on'] <= ref[0]})
    return results


def resolve_retained_run(checkpoints, *, publication_evidence=False):
    """Join verified archive and Diário checkpoints using the same run and window."""
    from .range_handoff import MAX_CHECKPOINT_LINE, _checkpoint

    archives, citations = [], {}
    scope = None
    with checkpoints.open('rb') as stream:
        while line := stream.readline(MAX_CHECKPOINT_LINE + 1):
            if len(line) > MAX_CHECKPOINT_LINE:
                raise ValueError('Municipal checkpoint exceeds the receipt size limit')
            entry, window = _checkpoint(line)
            payload = entry['result']
            retained = [item for item in payload.get('archive_coverage', ())
                        if item.get('kind') == 'pbh-recruitment']
            notices = [act for act in payload.get('publications', ())
                       if act.get('opening_citation') and DOM_ACT.fullmatch(act['url'])]
            if not retained and not notices:
                continue
            current = entry['run_id'], window
            if scope is not None and scope != current:
                raise ValueError('Municipal checkpoints must share one run and date range')
            scope = current
            archives.extend(retained)
            for act in notices:
                notice = {**act['opening_citation'], 'source_url': act['url'], 'published_on': act['date']}
                if publication_evidence:
                    matches = {req['sha256'] for req in payload['requests']
                               if req['url'] == act['listing_url'] and req['status'] == 200}
                    if len(matches) != 1:
                        raise ValueError('Official municipal summary receipt is missing or ambiguous')
                    sha, = matches
                    _body(checkpoints.parent.resolve() / 'bodies', sha, MAX_RESPONSE)
                    pdfs = [e['pdf_sha256'] for e in payload['editions'] if e['id'] == act['edition_id']
                            and e['url'] == act['listing_url'] and 'pdf_sha256' in e]
                    notice.update(title=act['title'], sha256=sha, edition_pdf=pdfs[0] if len(pdfs) == 1 else None)
                previous = citations.setdefault(act['url'], notice)
                if previous != notice:
                    raise ValueError('Municipal Diário checkpoints disagree on the same act')
    if scope is None:
        raise ValueError('No municipal evidence found in date-range checkpoints')
    return resolve_municipal_parents(citations.values(), archives, checkpoints.parent / 'bodies', scope[1])


def main():
    """Print verified historical parent evidence for a date-range crawler run."""
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkpoints', type=Path)
    args = parser.parse_args()
    print(json.dumps(resolve_retained_run(args.checkpoints), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
