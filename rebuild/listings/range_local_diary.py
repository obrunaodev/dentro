"""Read municipal daily editions from reviewed row and public controller formats."""

import re
from urllib.parse import parse_qsl, urlsplit

from rebuild.blind.handoff_html import ListingHTML, dates, normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.range_content import MAX_RESPONSE, PUBLICATION, _pdf_text
from rebuild.listings.range_http import retain
from rebuild.listings.scout_organizer import _links, _text



class _DiaryHTML(ListingHTML):
    def handle_starttag(self, tag, attrs):
        # Class tokens are cosmetic for anchors; URL and row identity remain strict.
        if tag == 'a':
            attrs = [(key, value) for key, value in attrs if key != 'class']
        super().handle_starttag(tag, attrs)


def _html(response):
    match = re.search(rb'charset=["\']?([a-z0-9-]+)', response.raw[:4096], re.I)
    encoding = match[1].decode().lower() if match else 'utf-8'
    if encoding not in ('utf-8', 'iso-8859-1', 'windows-1252'):
        raise ValueError('Unsupported municipal diary charset')
    return _DiaryHTML(response.raw.decode(encoding))


def _references(response, day, profile):
    page = _html(response)
    pattern = re.compile(profile['edition_link'])
    found = set()
    for node, url in _links(page, response.url):
        if not pattern.fullmatch(url):
            continue
        row = next((parent for parent in reversed(node['parents']) if parent['tag'] == 'tr'), node)
        text = normalized(_text(row))
        number = re.search(profile['listing_number'], text)
        if number and dates(text) == {day.isoformat()}:
            found.add((number[1], url))
    return sorted(found)


def _pdf(response, day, number, fetch, profile, deadline):
    source = response
    if profile.get('original_link'):
        links = {url for _, url in _links(_html(response), response.url)
                 if re.fullmatch(profile['original_link'], url)}
        if len(links) != 1:
            raise ValueError('Municipal edition does not identify one original PDF')
        url, = links
        source = fetch(url, parent=response.url, limit=MAX_RESPONSE)
        if source.url != url:
            raise ValueError('Municipal original URL changed')
    pages = _pdf_text(source.raw, deadline)
    cover = normalized(' '.join(pages[0].splitlines()[:12]))
    if not re.search(profile['printed_number'].replace('{number}',re.escape(number)), cover) or day.isoformat() not in dates(cover):
        raise ValueError('Municipal edition date or number does not match the original')
    return source, pages


def _controller_link(root, reference, expected):
    url = canonical_url(reference, root)
    parts = urlsplit(url)
    fields = parse_qsl(parts.query, keep_blank_values=True)
    if (parts.netloc != urlsplit(root).netloc or parts.path != urlsplit(root).path
            or len(fields) != len(expected) or dict(fields) != expected):
        raise ValueError('Municipal controller link changed endpoint or identity')
    return url


def _controller_editions(response, day):
    page = _html(response)
    stamp = day.strftime('%d/%m/%Y')
    for node in page.nodes:
        if 'card-jornal' not in node['attrs'].get('class', '').split():
            continue
        match = re.match(r"acaoCard\('([0-9]+)', '([0-9/]+)', '[01]', '[^']+', '([^']+)'",
                         node['attrs'].get('onclick',''))
        if not match or match[2] != stamp:
            continue
        number = match[1]
        yield number, _controller_link(response.url, match[3], {
            'acao':'md_pmj_doem_jornal_externo_imprimir_pdf','num_edicao':number,
            'id_orgao_publicacao':'0','data_publicacao':day.strftime('%Y%m%d'),
        })


def scan(root, day, fetch, profile, deadline):
    """Acquire reviewed municipal originals while preserving exact-date gaps."""
    result = {'editions': [], 'publications': [], 'gaps': []}
    listing = fetch(root)
    controller = profile['format'] == 'public_controller'
    entries = list(_controller_editions(listing, day)) if controller else _references(listing, day, profile)
    for number, url in entries:
        try:
            response = fetch(url, parent=listing.url, limit=MAX_RESPONSE)
            if response.url != url:
                raise ValueError('Municipal edition URL changed')
            source, pages = _pdf(response, day, number, fetch, profile, deadline)
            checksum = retain(fetch.directory,source.raw)
            text = retain(fetch.directory,'\f'.join(pages).encode())
            result['editions'].append({'edition_url':source.url,'date':day.isoformat(),'number':number,
                'edition_sha256':checksum,'pages':len(pages),'page_text_sha256':text,'reader':'dated_pdf_archive'})
            for page, body in enumerate(pages, 1):
                if body.strip() and PUBLICATION.search(normalized(body)):
                    result['publications'].append({'url':source.url,'date':day.isoformat(),'page':page,
                        'kind':'page_lead','pdf_sha256':checksum,'page_text_sha256':text})
        except (OSError, ValueError) as error:
            result['gaps'].append({'url':url,'date':day.isoformat(),'reason':str(error)[:240]})
    if not entries:
        result['gaps'].append({'url':root,'date':day.isoformat(),'reason':'municipal_date_absence_unproven'})
    return result
