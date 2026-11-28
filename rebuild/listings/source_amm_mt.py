"""Resolve exact issuer routes on the official AMM-MT municipal archive."""

from datetime import date, timedelta
import re
from urllib.parse import urlencode, urlsplit

from rebuild.core.text import dates, normalized
from rebuild.listings.range_http import retain
from rebuild.core.html import node_text, parse_referral_html, resolved_links


ORIGIN = 'https://amm.diariomunicipal.org/'
ROOT = ORIGIN + 'publicacoes/'


def entity(page, label):
    """Find the publisher's current entity identity and displayed short name."""
    expected = normalized(label)
    matches = {(node['attrs'].get('value', ''), normalized(node_text(node))) for node in page.nodes
               if node['tag'] == 'option' and normalized(node['attrs'].get('data-full', '')) == expected
               and any(p['tag'] == 'select' and p['attrs'].get('name') == 'e' for p in node['parents'])}
    if len(matches) != 1:
        raise ValueError('AMM-MT issuer has no unique official roster entry')
    (identity, short), = matches
    if not re.fullmatch(r'[1-9][0-9]{0,9}', identity) or not short:
        raise ValueError('AMM-MT issuer has no valid entity ID')
    return identity, short


def entity_root(identity):
    """Return the recognized public issuer search route."""
    if not isinstance(identity, str) or not re.fullmatch(r'[1-9][0-9]{0,9}', identity):
        raise ValueError('AMM-MT issuer has no valid entity ID')
    return ROOT + '?' + urlencode({'e': identity})


def rows(page, label):
    """Read dated act links only when the result row names the exact issuer."""
    for link, url in resolved_links(page, ROOT):
        if (urlsplit(url).netloc != 'amm.diariomunicipal.org'
                or not re.fullmatch(re.escape(ORIGIN) + r'publicacao/[1-9][0-9]{0,12}/', url)
                or not any(p['attrs'].get('id') == 'publications-list' for p in link['parents'])):
            continue
        children = [node for node in page.nodes if any(p is link for p in node['parents'])]
        labels = [normalized(node_text(node)) for node in children
                  if 'entity-title' in node['attrs'].get('class', '').split()]
        stamps = set().union(*(dates(node['attrs'].get('title', '')) for node in children
                               if 'date' in node['attrs'].get('class', '').split()))
        if labels == [normalized(label)] and len(stamps) == 1:
            yield next(iter(stamps)), url


def read_original(response, url, day, short):
    """Verify the dated original act and return its visible publication text."""
    if response.status != 200 or response.url != url:
        raise ValueError('AMM-MT original publication unavailable')
    html = parse_referral_html(response.raw)
    bodies = [node for node in html.nodes if node['attrs'].get('id') == 'publication-text'
              and any(p['tag'] == 'article' and p['attrs'].get('id') == 'publication-info' for p in node['parents'])]
    issuers = [normalized(node_text(node)) for node in html.nodes
               if 'entity-title' in node['attrs'].get('class', '').split()]
    links = [(node, target) for node,target in resolved_links(html, url)
             if node['attrs'].get('title') == 'Edição relacionada a essa publicação']
    expected = 'https://amm.diariomunicipal.org/edicoes/?dates=' + day
    if (len(bodies) != 1 or issuers != [short] or [target for _, target in links] != [expected]
            or not node_text(bodies[0])):
        raise ValueError('AMM-MT original does not confirm its issuer and edition date')
    return node_text(bodies[0])


def qualify(route, today, evidence, deadline, fetch):
    """Verify a current roster relationship and a recent original from the same issuer."""
    roster = fetch(ROOT, deadline)
    if roster.url != ROOT or roster.status != 200:
        raise ValueError('AMM-MT official roster unavailable')
    identity, short = entity(parse_referral_html(roster.raw), route['label'])
    root = entity_root(identity)
    listing = fetch(root, deadline)
    if listing.url != root or listing.status != 200:
        raise ValueError('AMM-MT official issuer listing unavailable')
    for day, url in list(rows(parse_referral_html(listing.raw), route['label']))[:3]:
        if not today - timedelta(days=90) <= date.fromisoformat(day) <= today:
            continue
        try:
            original = fetch(url, deadline)
            read_original(original, url, day, short)
        except (ValueError, OSError):
            continue
        return root, {**route, 'root': root, 'entity_id': identity, 'short': short,
                      'verification': 'amm_mt_entity_and_dated_original', 'date': day,
                      'listing_sha256': retain(evidence, listing.raw), 'roster_sha256': retain(evidence, roster.raw),
                      'original_url': url, 'original_sha256': retain(evidence, original.raw)}
    raise ValueError('AMM-MT issuer has no readable dated original in its public results')
