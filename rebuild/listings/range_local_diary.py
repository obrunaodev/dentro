"""Read municipal daily editions from reviewed row and public controller formats."""

import re
from urllib.parse import parse_qsl, urlsplit

from rebuild.core.html import ListingHTML
from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.listings.range_content import MAX_RESPONSE, PUBLICATION, _pdf_text
from rebuild.listings.range_http import retain
from rebuild.core.html import node_text, resolved_links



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
    for node, url in resolved_links(page, response.url):
        if not pattern.fullmatch(url):
            continue
        row_class = profile.get('edition_row_class')
        if row_class:
            row = next((parent for parent in reversed(node['parents'])
                        if row_class in (parent['attrs'].get('class') or '').split()), None)
            if row is None:
                continue
        else:
            row = next((parent for parent in reversed(node['parents']) if parent['tag'] == 'tr'), node)
        text = normalized(node_text(row))
        number = re.search(profile['listing_number'], text)
        if number and dates(text) == {day.isoformat()}:
            found.add((number[1], url))
    return sorted(found)


def _viewer_pdf(response, number):
    # The publisher embeds a literal PDF.js default URL in its exact edition page.
    links = re.findall(rb"defaultUrl:\s*\{\s*value:\s*'([^']+)'", response.raw)
    editions = re.findall(rb'<meta property="og:title" content="([0-9]+)"', response.raw)
    if len(links) != 1 or editions != [number.encode()]:
        raise ValueError('Municipal viewer does not prove its edition and PDF link')
    return canonical_url(links[0].decode('ascii'),response.url)


def _verify_pdf_cover(page, day, number, profile):
    lines = [normalized(line) for line in page.splitlines()[:18] if line.strip()]
    cover = ' '.join(lines)
    printed = profile.get('printed_number')
    if printed and not re.search(printed.replace('{number}',re.escape(number)), cover):
        raise ValueError('Municipal original edition number differs from the listing')
    if 'publisher' in profile:
        expected = profile['publisher']
        heads = {re.split(r'[,/|]| - ',line,maxsplit=1)[0].strip() for line in lines}
        labels = {re.sub(r'^(?:(?:prefeitura|camara) municipal|(?:do )?municipio) d[aeo] ', '', head)
                  for head in heads}
        titled = re.compile(r'\b(?:prefeitur[ao](?: municipal)?|prefeit[ao] municipal|(?:do )?municipio) d[aeo] '
                            + re.escape(expected) + r'\s*[-/]\s*mg(?=[,.;\s]|$)')
        if expected not in labels and not any(titled.search(line) for line in lines) and not any(re.fullmatch(r'(?:[a-z] ){2,}[a-z]', label)
                    and label.replace(' ','') == expected.replace(' ','') for label in labels):
            raise ValueError('Municipal original does not confirm its issuer')
        if not re.search(profile['printed_power'], cover):
            raise ValueError('Municipal original does not confirm its branch')
    if day.isoformat() not in dates(cover):
        # Some typography spreads letters in the Portuguese date as well as the city.
        folded = re.sub(r'(?<![a-z])(?:[a-z] ){2,}[a-z](?![a-z])',lambda m:m[0].replace(' ',''),cover)
        folded = re.sub(r'(?<=\d )de([a-z]+?)de(?= \d)',r'de \1 de',folded)
        if day.isoformat() not in dates(folded):
            raise ValueError('Municipal original edition date differs from the listing')


def _pdf(response, day, number, fetch, profile, deadline):
    source = response
    if profile.get('original_link'):
        if profile.get('format') == 'pdfjs_edition':
            links = {_viewer_pdf(response,number)}
        else:
            links = {url for _, url in resolved_links(_html(response), response.url)
                 if re.fullmatch(profile['original_link'], url)}
        if len(links) != 1:
            raise ValueError('Municipal edition does not identify one original PDF')
        url, = links
        if not re.fullmatch(profile['original_link'],url):
            raise ValueError('Municipal original leaves its reviewed download path')
        source = fetch(url, parent=response.url, limit=MAX_RESPONSE)
        if source.url != url:
            raise ValueError('Municipal original URL changed')
    pages = _pdf_text(source.raw, deadline)
    _verify_pdf_cover(pages[0],day,number,profile)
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
