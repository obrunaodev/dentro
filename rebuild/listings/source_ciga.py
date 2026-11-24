"""Verify dates and issuer on the CIGA public portal and original act."""

from datetime import timedelta
import re
from urllib.parse import urlencode, urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import retain
from rebuild.listings.scout_organizer import _links, _parse_referral_html, _text


ROOT = 'https://diariomunicipal.sc.gov.br/'


def _rows(listing, label, first, last):
    page = _parse_referral_html(listing.raw)
    links = {id(node): url for node, url in _links(page, ROOT)}
    pending = None
    for node in page.nodes:
        attrs = node['attrs']
        url = links.get(id(node), '')
        if node['tag'] == 'h4':
            pending = None
        if re.fullmatch(re.escape(ROOT) + r'atos/[1-9][0-9]{0,12}', url) and any(
                parent['tag'] == 'h4' for parent in node['parents']):
            pending = url
        if pending and node['tag'] == 'span' and 'quiet' in attrs.get('class', '').split():
            caption = _text(node)
            number = re.match(r'N\.[º°]\s*([0-9]+)\s*-', caption, re.I)
            stamped = dates(caption)
            if (number and pending.endswith('/' + number[1]) and len(stamped) == 1
                    and normalized(caption).endswith(' - ' + normalized(label))):
                day, = stamped
                if first <= day <= last:
                    yield day, pending
            pending = None


def _original_links(act):
    for node, url in _links(_parse_referral_html(act.raw), act.url):
        parts = urlsplit(url)
        if (_text(node) == 'Salvar original' and parts.netloc == 'diariomunicipal.sc.gov.br'
                and parts.path.startswith('/arquivosbd/atos/') and parts.path.lower().endswith('.pdf')
                and not parts.query):
            yield url


def _exact_response(fetch, url, redirect, deadline):
    response = fetch(url, deadline)
    if response.url == url and response.status in (301, 302, 303, 307, 308):
        location = response.headers.get('location')
        if location and canonical_url(location, url) == redirect:
            response = fetch(redirect, deadline)
            url = redirect
    if response.url != url or response.status != 200:
        raise ValueError('CIGA original path did not follow its reviewed publisher edge')
    return response


def qualify(route, today, evidence, deadline, fetch):
    """Confirm a CIGA entity, dated result and readable on-origin original PDF."""
    entity, label = route['entity_id'], route['label']
    if not re.fullmatch(r'[1-9][0-9]{0,11}', entity) or not label.strip():
        raise ValueError('Invalid CIGA issuer')
    first = today - timedelta(days=30)
    root = ROOT + '?' + urlencode({'r': 'site/portal', 'codigoEntidade': entity})
    query = root + '&' + urlencode({'q': '*:*', 'dataInicial': first.strftime('%d/%m/%Y'),
                                    'dataFinal': today.strftime('%d/%m/%Y')})
    listing = fetch(query, deadline)
    if listing.url != query or listing.status != 200:
        raise ValueError('CIGA dated listing unavailable')
    for day, act_url in list(_rows(listing, label, first.isoformat(), today.isoformat()))[:3]:
        identity = act_url.rsplit('/', 1)[1]
        act = _exact_response(fetch, act_url, 'https://static.dom.sc.gov.br/?r=site/atoView&id=' + identity, deadline)
        originals = set(_original_links(act))
        if len(originals) != 1:
            continue
        url, = originals
        storage = 'https://s3cache.dom.sc.gov.br' + urlsplit(url).path.removeprefix('/arquivosbd')
        original = _exact_response(fetch, url, storage, deadline)
        if not any(normalized(page) for page in _pdf_text(original.raw, deadline)):
            continue
        return root, {**route, 'root': root, 'verification': 'ciga_entity_and_dated_original',
                      'date': day, 'listing_sha256': retain(evidence, listing.raw),
                      'act_url': act_url, 'resolved_act_url': act.url, 'act_sha256': retain(evidence, act.raw),
                      'original_url': url, 'resolved_original_url': original.url,
                      'original_sha256': retain(evidence, original.raw)}
    raise ValueError('No scope-matched dated CIGA original was verified')
