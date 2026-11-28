"""Verify dates and issuer on the CIGA public portal and original act."""

from datetime import timedelta
import re
from urllib.parse import urlencode, urlsplit

from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import retain
from rebuild.core.html import ReferralHTML, node_text, parse_referral_html, resolved_links


ROOT = 'https://diariomunicipal.sc.gov.br/'


class _CigaHTML(ReferralHTML):
    def handle_starttag(self, tag, attrs):
        # The Diário repeats CSS classes on layout inputs; input identity and all link attributes stay strict.
        if tag == 'input':
            attrs = [(name, value) for name, value in attrs if name != 'class']
        super().handle_starttag(tag, attrs)


def ciga_html(response):
    """Preserve typed CIGA fields when snippets contain malformed UTF-8."""
    try:
        return parse_referral_html(response.raw, _CigaHTML)
    except UnicodeDecodeError:
        # Exact issuer, date and act checks still reject damaged identity fields.
        return _CigaHTML(response.raw.decode('utf-8', errors='replace'))


def _rows(listing, label, first, last):
    page = ciga_html(listing)
    links = {id(node): url for node, url in resolved_links(page, ROOT)}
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
            caption = node_text(node)
            number = re.match(r'N\.[º°]\s*([0-9]+)\s*-', caption, re.I)
            stamped = dates(caption)
            if (number and pending.endswith('/' + number[1]) and len(stamped) == 1
                    and normalized(caption).endswith(' - ' + normalized(label))):
                day, = stamped
                if first <= day <= last:
                    yield day, pending
            pending = None


def _pdf_links(act):
    for node, url in resolved_links(ciga_html(act), act.url):
        parts = urlsplit(url)
        if (parts.netloc == 'edicao.dom.sc.gov.br' and node['attrs'].get('id') == 'abrirPub'
                and node_text(node) == 'Abrir publicação (pdf)' and not parts.query
                and re.fullmatch(r'/20[0-9]{2}/(?:0[1-9]|1[0-2])/[0-9]+_edicao_[0-9]+_assinada[.]pdf', parts.path)):
            position = re.fullmatch(r'page=([1-9][0-9]{0,3})', urlsplit(node['attrs']['href']).fragment)
            if position and int(position[1]) <= 4096:
                yield 'publisher_signed_edition', url, int(position[1])
            continue
        if (parts.netloc != 'diariomunicipal.sc.gov.br' or not parts.path.startswith('/arquivosbd/atos/')
                or not parts.path.lower().endswith('.pdf') or parts.query):
            continue
        if node_text(node) == 'Salvar original':
            yield 'publisher_original_pdf', url, None
        elif node['attrs'].get('id') == 'abrirPub' and node_text(node) == 'Abrir publicação (pdf)':
            yield 'publisher_rendered_pdf', url, None


def _exact_response(fetch, url, redirect, deadline):
    response = fetch(url, deadline)
    if response.status == 200 and response.url == redirect:
        return response
    if response.url == url and response.status in (301, 302, 303, 307, 308):
        location = response.headers.get('location')
        if location and canonical_url(location, url) == redirect:
            response = fetch(redirect, deadline)
            url = redirect
    if response.url != url or response.status != 200:
        raise ValueError('CIGA original path did not follow its reviewed publisher edge')
    return response


def entity_root(entity):
    """Build CIGA's reviewed public entity landing URL."""
    if not re.fullmatch(r'[1-9][0-9]{0,11}', entity):
        raise ValueError('Invalid CIGA issuer')
    return ROOT + '?' + urlencode({'r': 'site/portal', 'codigoEntidade': entity})


def search_url(root, first, last):
    """Construct a CIGA search for an inclusive publication window."""
    return root + '&' + urlencode({'q': '*:*', 'dataInicial': first.strftime('%d/%m/%Y'),
                                   'dataFinal': last.strftime('%d/%m/%Y')})


def acquire(act_url, deadline, fetch):
    """Read the original PDF through its exact act and public storage links."""
    identity = act_url.rsplit('/', 1)[1]
    act = _exact_response(fetch, act_url, 'https://static.dom.sc.gov.br/?r=site/atoView&id=' + identity, deadline)
    links = set(_pdf_links(act))
    originals = {item for item in links if item[0] == 'publisher_original_pdf'}
    candidates = originals or links
    if len(candidates) != 1:
        raise ValueError('CIGA act does not advertise one official PDF')
    (pdf_kind, advertised, page), = candidates
    path = urlsplit(advertised).path
    storage = 'https://s3cache.dom.sc.gov.br' + ('/edicoes' + path if page else path.removeprefix('/arquivosbd'))
    original = _exact_response(fetch, advertised, storage, deadline)
    pages = _pdf_text(original.raw, deadline, page=page)
    if not any(page.strip() for page in pages):
        raise ValueError('CIGA original has no readable page text')
    return act, advertised, original, pages, pdf_kind, page


def qualify(route, today, evidence, deadline, fetch):
    """Confirm a CIGA entity, dated result and readable on-origin original PDF."""
    entity, label = route['entity_id'], route['label']
    if not re.fullmatch(r'[1-9][0-9]{0,11}', entity) or not label.strip():
        raise ValueError('Invalid CIGA issuer')
    root = entity_root(entity)
    for start, end in ((30, 0), (90, 31)):
        first, last = today - timedelta(days=start), today - timedelta(days=end)
        query = search_url(root, first, last)
        listing = fetch(query, deadline)
        if listing.url != query or listing.status != 200:
            raise ValueError('CIGA dated listing unavailable')
        for day, act_url in list(_rows(listing, label, first.isoformat(), last.isoformat()))[:5]:
            try:
                act, url, original, _, pdf_kind, page = acquire(act_url, deadline, fetch)
            except (ValueError, OSError):
                continue
            return root, {**route, 'root': root, 'verification': 'ciga_entity_and_dated_original',
                          'date': day, 'listing_url': query, 'listing_sha256': retain(evidence, listing.raw),
                          'act_url': act_url, 'resolved_act_url': act.url, 'act_sha256': retain(evidence, act.raw),
                          'original_url': url, 'resolved_original_url': original.url,
                          'pdf_kind': pdf_kind, 'edition_page': page,
                          'original_sha256': retain(evidence, original.raw)}
    raise ValueError('No scope-matched dated CIGA original was verified')
