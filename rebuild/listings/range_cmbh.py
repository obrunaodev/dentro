"""Verify Câmara de Belo Horizonte acts in the municipal gazette."""
from datetime import timedelta
import re

from rebuild.blind.handoff_html import ListingHTML
from rebuild.core.text import dates, normalized
from rebuild.institutions.source import decode
from rebuild.core.encoding import digest
from rebuild.listings.range_archive import _nav_target, inspect_archive
from rebuild.listings.range_gazettes import JSON_LIMIT, _bh_day, _bh_protocol, _bh_summary, _get


ISSUER = 'Câmara Municipal de Belo Horizonte', 'CMBH'
PORTARIA = re.compile(r'portaria\s+n[º°o.]?\s*(\d{1,3}(?:\.\d{3})+|\d{1,9})'
                      r'(?:\s*/\s*(\d{4})|,\s+de\s+(\d{1,2}\s+de\s+[a-z]+\s+de\s+\d{4}))\.?', re.ASCII)
APPROVED = re.compile(r'\bapos aprovacao no concurso publico\s+(?:n[º°o.]?\s*)?(\d{1,4}/\d{4})\b')
APPOINTS = re.compile(r'\bnomear\b')
BODY_BLOCKS = {'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}


def _number(text):
    match = PORTARIA.fullmatch(normalized(text))
    if match is None:
        return None, None
    number, year, written = match.groups()
    signed = next(iter(dates(written)), None) if written else None
    if written and signed is None:
        raise ValueError('cmbh_portaria_heading_date_unrecognized')
    return f"{number.replace('.', '')}/{year or signed[:4]}", signed


def _portarias(nodes):
    sections, current = {}, None
    for node in nodes:
        if node['tag'] not in BODY_BLOCKS:
            continue
        text = normalized(''.join(node['text']))
        number, signed = _number(text)
        if number:
            current = sections.setdefault(number, {'number': number, 'signed_date': signed, 'concurso_appointments': []})
            if current['signed_date'] != signed:
                raise ValueError('cmbh_portaria_heading_date_conflict')
        elif current is not None and APPOINTS.search(text):
            approvals = APPROVED.findall(text)
            current['concurso_appointments'] = sorted(set(current['concurso_appointments'] + approvals))
    return list(sections.values())


def _published_act(fetch, publisher, item):
    raw = _get(fetch, item['body_url'], parent=item['listing_url'], limit=JSON_LIMIT, headers={'Referer': publisher})
    envelope = decode(raw)
    record = envelope.get('data') if isinstance(envelope, dict) and envelope.get('success') is True else None
    if not isinstance(record, dict):
        raise ValueError('cmbh_dom_act_body_unrecognized')
    org, html = record.get('orgao'), record.get('conteudo_html')
    ids = {'id': int(item['publication_id']), 'edicao_id': item['edition_id'], 'orgao_id': item['issuer_id']}
    if (any(type(record.get(key)) is not int or record[key] != value for key, value in ids.items())
            or record.get('titulo_ato') != item['title'] or not isinstance(org, dict)
            or type(org.get('id')) is not int or org['id'] != item['issuer_id']
            or (org.get('nome_orgao'), org.get('sigla_orgao')) != ISSUER or org.get('poder') != 'L'):
        raise ValueError('cmbh_dom_act_identity_mismatch')
    if not isinstance(html, str) or not html.lstrip().startswith('<'):
        raise ValueError('cmbh_dom_act_body_unrecognized')
    reader = ListingHTML(html)
    if not any(normalized(''.join(node['text'])) for node in reader.nodes):
        raise ValueError('cmbh_dom_act_body_unrecognized')
    return dict(item, body_sha256=digest(raw), portarias=_portarias(reader.nodes))


def _gap(gaps, url, stage, error, *, day=None):
    gap = {'url': url, 'stage': stage, 'reason': str(error)[:240]}
    if day is not None:
        gap['date'] = day.isoformat()
    gaps.append(gap)


def _read_edition(fetch, publisher, api, listing, row, day, gaps):
    summary = f"{api}/edicoes/{row['id']}/sumario"
    metadata = {'id': row['id'], 'date': day.isoformat(), 'url': summary}
    try:
        raw = _get(fetch, summary, parent=listing, limit=JSON_LIMIT, headers={'Referer': publisher})
        candidates = _bh_summary(raw, metadata, publisher, api, issuer=ISSUER)
    except ValueError as error:
        _gap(gaps, summary, 'edition_summary', error, day=day)
        return []
    verified = []
    for item in candidates:
        try:
            verified.append(_published_act(fetch, publisher, item))
        except ValueError as error:
            _gap(gaps, item['body_url'], 'act_body', error, day=day)
    return verified


def _read_day(fetch, publisher, script, api, day, coverage, gaps):
    template = f'{api}/edicoes/buscarpublicacaopordata?data={{date}}'
    listing = template.format(date=day.isoformat())
    evidence = {'date': day.isoformat(), 'listing_url': listing, 'edition_ids': [], 'publication_count': 0}
    coverage['days'].append(evidence)
    try:
        rows = _bh_day(fetch, publisher, script, template, day)
    except ValueError as error:
        _gap(gaps, listing, 'edition_listing', error, day=day)
        evidence['state'] = 'blocked'
        return []
    coverage['listing_urls'].append(listing)
    evidence['edition_ids'] = [row['id'] for _, row in rows]
    before = len(gaps)
    acts = [act for _, row in rows for act in _read_edition(fetch, publisher, api, listing, row, day, gaps)]
    evidence.update(state='partial' if len(gaps) != before else 'complete', publication_count=len(acts))
    return acts


def _act_reference(item):
    return {key: item[key] for key in ('url', 'date', 'title', 'portarias')}


def _caption_resolution(item, indexed, by_number):
    title, _, _ = item['title'].rpartition(' - ')
    try:
        number, _ = _number(title)
    except ValueError:
        number = None
    named = by_number.get(number, [])
    linked = indexed.get(item['url'])
    if len(named) > 1:
        status = 'ambiguous'
    elif len(named) == 1 and linked:
        status = 'confirmed' if named[0]['url'] == linked['url'] else 'conflict'
    else:
        status = 'unresolved'
    return {'status': status, 'caption': item['title'], 'caption_date': item['date'], 'claimed_portaria': number,
            'listing_url': item['listing_url'], 'linked_url': item['url'],
            'linked_publication': _act_reference(linked) if linked else None,
            'named_publications': [_act_reference(act) for act in named]}


def _check_captions(root, window, fetch, profile, result):
    archive = inspect_archive(root, window, fetch, profile)
    result['gaps'].extend(gap for gap in archive['gaps'] if gap['reason'] not in (
        'institution_archive_scope_pending', 'institution_archive_caption_requires_publisher_confirmation'))
    indexed = {item['url']: item for item in result['publications']}
    by_number = {}
    for item in indexed.values():
        for subsection in item['portarias']:
            by_number.setdefault(subsection['number'], []).append(item)
    captions = [_caption_resolution(item, indexed, by_number) for item in archive['publications']]
    for coverage in archive['archive_coverage']:
        if coverage.get('reason') == 'institution_archive_caption_requires_publisher_confirmation':
            coverage.pop('reason')
            coverage['state'] = 'observed'
        coverage['caption_resolutions'] = [item for item in captions if item['listing_url'] in {
            page['url'] for page in coverage['pages']}]
    result['archive_coverage'].extend(archive['archive_coverage'])
    for caption in captions:
        if caption['status'] in ('unresolved', 'ambiguous'):
            _gap(result['gaps'], caption['listing_url'], 'appointment_caption', f"cmbh_caption_{caption['status']}")


def scan_cmbh(root, window, fetch, *, profile):
    """Read the gazette linked by the Câmara and cross-check the separate appointment index."""
    publisher = profile['publisher_url']
    if not isinstance(publisher, str) or not re.fullmatch(r'https://[a-z0-9.-]+/', publisher):
        raise ValueError('cmbh_dom_publisher_root_unqualified')
    coverage = {'id': 'municipal-legislative-dom', 'kind': 'cmbh_dom_archive', 'state': 'blocked',
                'url': publisher, 'issuer': ISSUER[0], 'listing_urls': [], 'days': []}
    result = {'editions': [], 'publications': [], 'gaps': [], 'archive_coverage': [coverage]}
    origin = fetch(root)
    try:
        target = _nav_target(origin, publisher)
        script, api = _bh_protocol(target, window[0], fetch, profile, parent=origin.url,
                                   extra_markers=(b'/v1/edicoes/atos/', b',"/publicado")'))
    except ValueError as error:
        _gap(result['gaps'], publisher, 'reader_protocol', error)
    else:
        for offset in range((window[1] - window[0]).days + 1):
            day = window[0] + timedelta(days=offset)
            result['publications'].extend(_read_day(fetch, publisher, script, api, day, coverage, result['gaps']))
        if coverage['listing_urls']:
            coverage['state'] = 'partial' if result['gaps'] else 'complete'
    try:
        _check_captions(root, window, fetch, profile, result)
    except ValueError as error:
        _gap(result['gaps'], root, 'appointment_index', error)
    return result
