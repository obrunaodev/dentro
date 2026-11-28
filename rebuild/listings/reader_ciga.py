"""Reconstruct a CIGA act from its dated municipal listing and dedicated official PDF."""

from datetime import date
import re
from time import monotonic
from urllib.parse import urlsplit

from rebuild.core.encoding import canonical, digest
from rebuild.listings import source_ciga as source
from rebuild.listings.national_source_leads import publisher_candidates
from rebuild.listings.range_ciga import _issuer_heading, _next_page
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import MAX_RESPONSE


def authority(target):
    """Resolve the current verified CIGA entity against the exact IBGE scope and power."""
    scope = target['root']['scope']
    profile, proof = target['profile'], target['publisher_evidence']
    entity, label = profile['entity_id'], profile['entity_label']
    root = source.entity_root(entity)
    if (proof.get('verification') != 'ciga_entity_and_dated_original'
            or (proof.get('root'), target['url']) != (root, root)
            or (proof.get('entity_id'), proof.get('label')) != (entity, label)
            or not any(r['provider'] == 'ciga' and (r['entity_id'], r['label'], r['branch']) ==
                       (entity, label, proof.get('branch')) for r in publisher_candidates(scope))):
        raise ValueError('CIGA entity is not the verified issuer for this municipality and power')
    return label


def _listing(receipts, root, label, day, act_url, directory):
    from rebuild.listings.reader_act_evidence import _capture

    parents, _, _ = _capture(receipts, root, directory)
    if None not in parents:
        raise ValueError('CIGA source has no captured root')
    query = source.search_url(root, day, day)
    parent, current = root, query
    for number in range(1, 13):
        parents, sha, listing = _capture(receipts, current, directory)
        if parent not in parents or not _issuer_heading(source.ciga_html(listing), root, label):
            raise ValueError('CIGA dated listing differs from its enrolled issuer or pagination')
        stamp = day.isoformat()
        if (stamp, act_url) in source._rows(listing, label, stamp, stamp):
            from rebuild.core.html import node_text, resolved_links
            titles = {node_text(a) for a,u in resolved_links(source.ciga_html(listing),current)
                      if u==act_url and any(p['tag']=='h4' for p in a['parents'])}
            return current, sha, titles.pop() if len(titles)==1 else ''
        parent, current = current, _next_page(listing, query, number)
        if current is None:
            break
    raise ValueError('CIGA dated issuer listing does not identify this act')


def _linked(receipts, requested, destination, parent, directory, checksum, *, pdf=False):
    from rebuild.listings.reader_act_evidence import _capture

    redirects = {r['status'] for r in receipts if r.get('url') == requested and r.get('parent') == parent
                 and r.get('method') == 'GET'}
    if redirects == {200}:
        actual = requested
    elif redirects and redirects <= {301, 302, 303, 307, 308}:
        parent, actual = requested, destination
    else:
        raise ValueError('CIGA original has missing or conflicting publisher edges')
    limit = MAX_RESPONSE if pdf else 3 * 1024 * 1024
    parents, _, response = _capture(receipts, actual, directory, checksum=checksum, limit=limit)
    if parent not in parents:
        raise ValueError('CIGA original was reached through another publisher edge')
    return response


def reconstruct(payload, item, directory, target, *, with_title=False):
    """Bind an individual original to its issuer and replay its text from verified PDF bytes."""
    label = authority(target)
    root, receipts = target['url'], payload['requests']
    day, url = date.fromisoformat(payload['day']), item['url']
    number = re.fullmatch(re.escape(source.ROOT) + r'atos/([1-9][0-9]{0,12})', url)
    if not number or item['edition_page'] is not None:
        raise ValueError('CIGA shared edition needs an independently bounded act')
    parent, listing_sha, title = _listing(receipts, root, label, day, url, directory)
    card = _linked(receipts, url, 'https://static.dom.sc.gov.br/?r=site/atoView&id=' + number[1],
                   parent, directory, item['act_sha256'])
    links = set(source._pdf_links(card))
    preferred = {row for row in links if row[0] == 'publisher_original_pdf'} or links
    if (preferred != {(item['pdf_kind'], item['original_url'], None)}
            or item['pdf_kind'] not in ('publisher_original_pdf', 'publisher_rendered_pdf')):
        raise ValueError('CIGA act does not uniquely advertise this dedicated PDF')
    advertised = item['original_url']
    storage = 'https://s3cache.dom.sc.gov.br' + urlsplit(advertised).path.removeprefix('/arquivosbd')
    pdf = _linked(receipts, advertised, storage, card.url, directory, item['doc_sha256'], pdf=True)
    if pdf.url != item['resolved_original_url']:
        raise ValueError('CIGA captured PDF differs from the resolved publisher URL')
    pages = _pdf_text(pdf.raw, monotonic() + 25)
    text = '\f'.join(pages)
    if (type(item['page']) is not int or not 1 <= item['page'] <= len(pages)
            or digest(text.encode()) != item['page_text_sha256']):
        raise ValueError('CIGA retained page text differs from the original PDF')
    identity = [target['root']['scope'], root, day.isoformat(), listing_sha, url,
                item['act_sha256'], advertised, item['doc_sha256']]
    verified = label, text, dict(url=pdf.url, document_digest=item['doc_sha256'], proof_id=digest(canonical(identity)))
    return (*verified,title) if with_title else verified
