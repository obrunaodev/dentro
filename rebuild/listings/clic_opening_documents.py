"""Acquire exact opening PDFs reached through reviewed CLIC document hosts."""
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import ListingHTML
from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.core.encoding import digest
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import MAX_RESPONSE


def _download_target(response):
    if response.headers.get('content-type','').partition(';')[0].lower() != 'text/html':
        raise ValueError('CLIC opening response is neither PDF nor HTML')
    listing = ListingHTML(response.raw.decode('utf-8'))
    links = set()
    for node in listing.links:
        attrs = node['attrs']
        caption = normalized(' '.join(node['text']))
        if attrs.get('type') != 'application/pdf' and caption not in ('baixar pdf','download pdf'):
            continue
        target = canonical_url(attrs['href'],response.url)
        if target != response.url and urlsplit(target).hostname == urlsplit(response.url).hostname:
            links.add(target)
    if len(links) != 1:
        raise ValueError('Official opening page lacks a unique same-host PDF link')
    return links.pop()


def printed_opening(pages):
    """Identify the original municipal publication from its first-page document header."""
    lines = [line.strip() for line in pages[0].splitlines() if line.strip()][:30]
    header = lines[:12]
    identifiers = [match[1] for line in header if (match := re.fullmatch(r'Documento:\s*([1-9][0-9]{5,12})',line))]
    stamps = {stamp for line in header if normalized(line).startswith('publicacao:') for stamp in dates(line)}
    opening = next((pos for pos,line in enumerate(lines)
                    if normalized(line)=='edital de abertura de inscricoes'),None)
    if (len(identifiers)!=1 or len(stamps)!=1
            or not any(normalized(line).startswith('concursos n') for line in header)
            or opening is None or any('retificacao' in normalized(line) for line in lines[:opening])):
        raise ValueError('Exact original CLIC opening header unavailable')
    return {'document_number':identifiers[0],'published_on':stamps.pop()}


def inspect(inventory, fetch, hosts, deadline, extract=_pdf_text):
    """Follow only explicit opening referrals and surface blocked originals as evidence gaps."""
    verified, gaps = [], []
    refs = sorted({url for row in inventory['leads'] for url in row['opening_refs']
                   if urlsplit(url).hostname in hosts})
    for url in refs:
        try:
            result = fetch(url,parent=inventory['index_url'],limit=MAX_RESPONSE)
            if not result.raw.startswith(b'%PDF-'):
                target = _download_target(result)
                result = fetch(target,parent=result.url,limit=MAX_RESPONSE)
            proof = printed_opening(extract(result.raw,deadline))
        except (IndexError, OSError, ValueError) as error:
            gaps.append({'url':url,'reason':str(error)[:240]})
            continue
        verified.append({**proof,'url':result.url,'sha256':digest(result.raw)})
    return verified,gaps
