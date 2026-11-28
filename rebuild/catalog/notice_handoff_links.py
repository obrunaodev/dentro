"""Recheck retained event rows before associating notice PDFs with a reviewed opening."""

from datetime import date
import json
import re

from rebuild.blind.handoff import _StaticHandoffHTML
from rebuild.blind.handoff_html import ListingHTML
from rebuild.blind.handoff_pdf_limits import HTML_BYTES
from rebuild.blind.handoff_parent_lead import opening_referral
from rebuild.blind.handoff_trust import edge_allowed, validate_policy
from rebuild.core.urls import canonical_url
from rebuild.evidence.spool import MAX_REVIEWED_PDF_BYTES
from rebuild.core.encoding import digest
from rebuild.listings.range_handoff import _body
from rebuild.catalog.notice_parent import resolve_reviewed_parent


def _listing_rows(raw, listing_url, policy):
    rows = _StaticHandoffHTML(raw.decode('utf-8')).rows(listing_url)
    attached, opening = {}, []
    for row in rows:
        if row['chrome'] or row['next'] or not row['date'] or row['ambiguous_date'] or row['date_error']:
            continue
        try:
            source = canonical_url(row['href'], listing_url)
            target = edge_allowed(policy, listing_url, source)
            parent = opening_referral(row, listing_url, policy)
        except ValueError:
            continue
        if parent is not None and parent not in opening:
            opening.append(parent)
        if target['kind'] != 'restricted':
            attached.setdefault((source, row['row'], row['date']), set()).add(row['caption'])
    return opening, attached


def _pdf(blobs, attachment):
    checksum = attachment.get('sha256')
    if not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum):
        raise ValueError('Retained notice SHA-256 required')
    raw = _body(blobs, checksum, MAX_REVIEWED_PDF_BYTES)
    if not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-1024:]:
        raise ValueError('Retained notice PDF is incomplete')
    return checksum


def _edition(parent):
    identity = parent.get('opening_identity')
    if identity is not None:
        value, fallback_year = identity['identifier'], identity['signed_on'][:4]
    else:
        value, fallback_year = parent['opening_identifier'], None
    match = re.fullmatch(r'0*([1-9][0-9]{0,5})(?:/(20[0-9]{2}))?', value)
    if match and (year := match[2] or fallback_year):
        return f'{match[1]}/{year}'
    return None


def verify_handoff_links(connection, blobs, policy, referral, opening_pdf, candidates, *, opening_pdf_url=None):
    """Resolve exact same-listing acquired notices without publishing a lifecycle update."""
    listing = referral['listing_url']
    html = _body(blobs, referral['listing_sha256'], HTML_BYTES)
    opening, rows = _listing_rows(html, listing, policy)
    pointer = {key: value for key, value in referral.items() if key not in ('listing_url', 'listing_sha256')}
    if opening != [pointer]:
        return {'status':'held', 'reason':'opening_referral_unverified'}
    source = opening_pdf_url if opening_pdf_url is not None else referral['url']
    if source != referral['url'] and component_download(html, referral, source, policy) is None:
        return {'status':'held', 'reason':'opening_download_unverified'}
    parent = resolve_reviewed_parent(connection, source, digest(opening_pdf))
    if parent['status'] != 'resolved':
        return parent
    declared = referral['declared_identifier']
    if declared is not None and declared != _edition(parent):
        return {'status':'held', 'reason':'opening_identifier_mismatch'}
    return {**parent, **verified_notice_rows(blobs, referral, candidates, rows, policy=policy,
                                             html=html)}


def _document_components(html, listing):
    for link in ListingHTML(html.decode('utf-8')).links:
        try:
            target = canonical_url(link['attrs']['href'], listing)
        except ValueError:
            continue
        for parent in link['parents']:
            if 'docman_document' in parent['attrs'].get('class', '').split():
                yield id(parent), target, link['attrs']


def opening_download(blobs, referral, policy):
    """Select a unique download from the DOCman component containing the opening."""
    listing = referral['listing_url']
    html = _body(blobs, referral['listing_sha256'], HTML_BYTES)
    entries = tuple(_document_components(html, listing))
    source = referral['url']
    owners = {key for key, url, _ in entries if url == source}
    proposed = {url for key, url, attrs in entries if key in owners and url != source
                and (attrs.get('data-id') or 'docman_download__button' in attrs.get('class', '').split())}
    if len(proposed) > 1:
        raise ValueError('Opening component lists multiple downloads')
    if proposed:
        download, = proposed
        if component_download(html, referral, download, policy):
            return download
    return source


def component_download(html, ref, pdf_url, policy):
    """Return the native document ID for title and download links in one source component."""
    listing = ref['listing_url']
    edge_allowed(policy, listing, pdf_url)
    components = {ref['url']: set(), pdf_url: set()}
    identifiers = {}
    for component, target, attrs in _document_components(html, listing):
        if target in components:
            components[target].add(component)
        if value := attrs.get('data-id'):
            identifiers.setdefault(component, set()).add(value)
    matches = components[ref['url']] & components[pdf_url]
    if len(matches) == 1:
        ids = identifiers.get(matches.pop(), set())
        if len(ids) == 1 and re.fullmatch(r'[0-9]{1,20}', value := ids.pop()):
            return value
    return None


def verified_notice_rows(blobs, referral, candidates, rows, *, policy, html):
    """Verify dated notices and their retained PDFs against the exact event HTML."""
    listing = referral['listing_url']
    linked = {}
    for item in candidates:
        source, day = item['official_url'], item['publication_date']
        if date.fromisoformat(day) < date.fromisoformat(referral['published_on']) or source == referral['url']:
            continue
        origins = [origin for origin in item['listing_origins']
                   if origin['listing_url'] == listing and origin['listing_sha256'] == referral['listing_sha256']
                   and (source, origin['listing_row'], day) in rows and source == origin['official_url']]
        if not origins:
            continue
        attachments = [file for file in item['attachments'] if file['status'] == 'acquired'
                       and (file['url'] == source or component_download(
                           html, {'listing_url':listing, 'url':source}, file['url'], policy))]
        if origins and len(attachments) == 1:
            checksum = _pdf(blobs, attachments[0])
            captions = {title for origin in origins for title in rows[source,origin['listing_row'],day]}
            if len(captions) != 1:
                return {'status':'held', 'reason':'conflicting_notice_caption'}
            value = {'source_url':attachments[0]['url'], 'published_on':day, 'sha256':checksum, 'title':captions.pop()}
            if linked.setdefault(item['publication_id'], value) != value:
                return {'status':'held', 'reason':'conflicting_notice_identity'}
    return {'verified_notice_links':list(linked.values())}


def _read_artifact(path, maximum):
    with path.open('rb') as stream:
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError('Retained handoff artifact exceeds its byte boundary')
    return raw


def verify_retained_handoff(connection, handoff, policy_path, opening_url, opening_pdf):
    """Read the exact opening and notice bodies in an isolated handoff artifact."""
    report = json.loads(_read_artifact(handoff/'handoff.json', 8 * 1024 * 1024))
    policy = json.loads(_read_artifact(policy_path, 256 * 1024))
    policy = policy.get('policy', policy)
    validate_policy(policy)
    distinct = {json.dumps(ref, sort_keys=True) for branch in report['reports']
                for ref in branch.get('parent_opening_referrals', ()) if ref['url'] == opening_url}
    if len(distinct) != 1:
        return {'status':'held', 'reason':'opening_referral_unavailable_or_ambiguous'}
    ref = json.loads(distinct.pop())
    rows = _read_artifact(handoff/'candidates.jsonl', 8 * 1024 * 1024).splitlines()
    return verify_handoff_links(connection, (handoff/'blobs').resolve(), policy, ref, opening_pdf,
                                [json.loads(line) for line in rows if line])
