"""Qualify an original paginated gazette opening and the organizer's current status."""

from datetime import datetime
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from time import monotonic

from rebuild.core.text import normalized
from rebuild.catalog.edition_opening_policy import _signed
from rebuild.core.encoding import digest
from rebuild.core.html import bare_host, node_text, parse_referral_html, resolved_links
from rebuild.native.adapter import _run


_CITATION = re.compile(
    r'edital n[º°o.]*\s*(\d{1,6}),? de (\d{2}/\d{2}/\d{4}),? publicado no '
    r'(?:diario oficial|do[a-z]{1,5}) n[º°o.]*\s*(\d+),\s*(\d{2}/\d{2}/\d{4}),\s*pags?\.? (\d+)(?: a (\d+))?')
_HEADING = re.compile(r'edital n[º°o.]*\s*(\d{1,6}),? de (.+)')
_ORGANIZER = re.compile(r'executado pel[oa] ([^.;]{4,100})[.;]')


def _capture(work, checksum):
    if not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum):
        raise ValueError('Retained source digest required')
    path = (work / checksum).resolve()
    if not path.is_relative_to(work.resolve()) or not 0 < path.stat().st_size <= 3 * 1024 * 1024:
        raise ValueError('Retained source exceeds its boundary')
    raw = path.read_bytes()
    if digest(raw) != checksum:
        raise ValueError('Retained source differs from its digest')
    return raw


def _page(raw, number):
    binary = shutil.which('pdftotext')
    if binary is None or not 1 <= number <= 2000 or b'%%EOF' not in raw[-1024:]:
        raise ValueError('Original gazette PDF page cannot be checked')
    with TemporaryDirectory() as folder:
        path = Path(folder) / 'gazette.pdf'
        path.write_bytes(raw)
        output, _ = _run([binary, '-f', str(number), '-l', str(number), str(path), '-'],
                         monotonic() + 10, 256 * 1024)
    return output.decode().splitlines()


def _official_heading(lines, number, signed, edition, published, page):
    header = normalized(' '.join(lines[:6]))
    editions = [normalized(line) for line in lines
                if re.match(rf'^n[º°o.]\s*{edition},', normalized(line))]
    if (not re.search(rf'\bpagina {page}\b', header) or len(editions) != 1
            or _signed(editions[0]) != published):
        raise ValueError('Printed gazette edition does not match the official citation')
    hits = []
    for i, line in enumerate(lines):
        heading = _HEADING.fullmatch(normalized(line))
        if heading and int(heading[1]) == number:
            try:
                if _signed(heading[2]) == signed:
                    hits.append(i)
            except ValueError:
                continue
    if len(hits) != 1:
        raise ValueError('Opening heading is ambiguous on its cited page')
    i, = hits
    tail = ' '.join(' '.join(lines[i+1:i+30]).split())
    if not normalized(tail).startswith('concurso publico para o provimento'):
        raise ValueError('Cited act is not a concurso opening')
    issuer = []
    for line in reversed(lines[max(0, i-4):i]):
        if not line.strip() or not line.strip().isupper():
            break
        issuer.insert(0, line.strip())
    return ' '.join(issuer), tail


def qualify(raw, day, referral, work):
    """Reconcile the exact gazette locator, original opening and live organizer event."""
    index, details = referral['official_chain'][-2:]
    if bare_host(index['url']) != bare_host(details['url']):
        raise ValueError('Opening details are outside the verified institutional archive')
    html = parse_referral_html(_capture(work, details['sha256']))
    citations = {_CITATION.fullmatch(normalized(node_text(node))) for node, url in resolved_links(html, details['url'])
                 if url == referral['edital_url']}
    citations.discard(None)
    if len(citations) != 1:
        raise ValueError('Exact printed gazette locator required')
    citation, = citations
    number, signed, edition, published, page, end = citation.groups()
    signed, published = (datetime.strptime(value, '%d/%m/%Y').date() for value in (signed, published))
    start, last = int(page), int(end or page)
    if not signed <= published <= day or not start <= last <= start + 60:
        raise ValueError('Invalid gazette dates or page bounds')
    issuer, tail = _official_heading(_page(raw, start), int(number), signed, int(edition), published, start)
    candidate = referral['candidate']
    norm = normalized(tail)
    organizer = _ORGANIZER.search(norm)
    printed = re.findall(r'https?://[^\s;]+', norm)
    if (not issuer or organizer is None or candidate.casefold().removeprefix('https://').removeprefix('www.')
            not in {url.split('://',1)[1].removeprefix('www.') for url in printed}):
        raise ValueError('The original edital does not name the exact banca event')
    event = parse_referral_html(_capture(work, referral.get('candidate_sha256')))
    status = normalized(' '.join(event.nodes[0]['text'])[:90000]) if event.nodes else ''
    if (not re.search(rf'\bedital:\s*0*{int(number)}/{signed.year} de {signed:%d/%m/%Y}\b', status)
            or 'situacao: em andamento' not in status):
        raise ValueError('Banca does not confirm this exact opening is ongoing')
    return f'{int(number)}/{signed.year}', issuer, published, signed, organizer[1].title()
