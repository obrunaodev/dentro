"""Qualify an advertised gazette edition from a scoped public directory lead."""
from datetime import timedelta, date
import re
from urllib.parse import urlsplit

from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import _one_request
from rebuild.transport.bodies import retain
from rebuild.listings import source_issue_calendar as calendar


def _masthead(pages, route, today):
    # A decree on page one can predate its publication. Its dateline belongs to the act.
    start_of_acts = r'^(?:atos? (?:do|da|dos|das)\b|(?:decreto|portaria|resolucao|edital|lei)\s+(?:n[º°o.]*\s*|\d))'
    banner = []
    for line in pages[0].splitlines()[:18]:
        if re.match(start_of_acts, normalized(line)):
            break
        banner.append(line)
    text = '\n'.join(banner)
    heading = normalized(' '.join(text.splitlines()[:7]))
    token = re.escape(normalized(route['edition_issuer']))
    gazette = r'diario (?:oficial|eletronico|da justica|do legislativo)'
    if route['scope'].startswith('state:executive:'):
        # A city/date line can mention a different UF. Require the jurisdiction in the masthead itself.
        territory = r'(?:estado d[aeo] |diario oficial d[aeo] )'
        same_issuer = re.search(r'\b' + territory + token + r'\b(?! d[aeo] (?:sul|norte)\b)', heading)
    else:
        same_issuer = re.search(r'\b' + token + r'\b', heading.replace(' do estado ', ' '))
    if not same_issuer or not re.search(r'\b' + gazette + r'\b', heading):
        raise ValueError('Gazette edition masthead does not match this scope')
    stamps = dates(text)
    if len(stamps) != 1:
        raise ValueError('Gazette edition date is ambiguous')
    day = date.fromisoformat(stamps.pop())
    if not today - timedelta(days=30) <= day <= today:
        raise ValueError('Gazette edition date is stale')
    return day.isoformat()


def _edition_links(html, base, today):
    from rebuild.listings.source_discovery_worker import DirectoryLinks

    editions, downloads = {}, {}
    for label, href in DirectoryLinks(html).links:
        if not label or len(label) > 160:
            continue
        try:
            url = canonical_url(href, base)
            if urlsplit(url).hostname != urlsplit(base).hostname or url == base:
                continue
            if re.search(r'\b(?:diario|edicao)\b', label):
                # Some indexes expose their official date as a DD-MM-YYYY filename.
                label = re.sub(r'\b(\d{2})-(\d{2})-(\d{4})\b', r'\1/\2/\3', label)
                stamped, options = dates(label), editions
            elif label in ('download (pdf)', 'baixar pdf', 'baixar (pdf)') and '.pdf' in url.lower():
                stamped, options = dates(url), downloads
            else:
                continue
        except ValueError:
            continue
        if len(stamped) == 1:
            stamp = stamped.pop()
            if today - timedelta(days=30) <= date.fromisoformat(stamp) <= today:
                options[url] = stamp
    # A date in an href only corroborates a separate visible edition label.
    labelled = set(editions.values())
    return {u: d for u, d in downloads.items() if d in labelled} | editions


def qualify(route, today, evidence, deadline, fetch):
    """Require a dated listing link and an independently matching original PDF masthead."""
    from rebuild.listings.source_discovery_worker import _fetch, _probe

    root = route['url']
    proof = _probe(root, evidence, deadline, fetch)
    if 'sha256' not in proof:
        raise ValueError('Official gazette directory unavailable')
    raw = (evidence / proof['sha256']).read_bytes()
    try:
        html = raw.decode('utf-8')
    except UnicodeDecodeError:
        html = raw.decode('latin-1')
    candidates = _edition_links(html, proof['url'], today)
    script = calendar.advertised_script(html, proof['url'])
    members, calendar_proof = {}, {}
    if script:
        for offset in range(4):
            stamp = today - timedelta(days=offset)
            members, calendar_proof = calendar.listed(script, proof['url'], stamp,
                                                       lambda url, parent: fetch(url, deadline), evidence)
            if members:
                break
        candidates = {url: stamp.isoformat() for url in members}
    for url, expected in sorted(candidates.items(), key=lambda item: item[1], reverse=True)[:3]:
        try:
            response = (_one_request(url, 'GET', None, {}, 16 * 1024 * 1024, deadline, contexts={})
                        if fetch is _fetch else fetch(url, deadline))
            if response.status != 200 or response.url != url:
                continue
            pages = _pdf_text(response.raw, deadline, page=None if script else 1)
            day = _masthead(pages, route, today)
            if day != expected:
                continue
            if script:
                calendar.verify_original(pages, members[url])
        except (OSError, ValueError):
            continue
        return proof['url'], {**route, **calendar_proof, 'verification': 'official_directory_and_dated_original',
                      'root': proof['url'], 'listing_sha256': proof['sha256'], 'edition_day': day,
                      'original_url': url, 'original_sha256': retain(evidence, response.raw)}
    raise ValueError('Official directory has no matching dated original PDF')
