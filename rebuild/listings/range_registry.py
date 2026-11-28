"""Record official institution membership without granting archive authority."""
import re
from urllib.parse import urljoin, urlsplit

from rebuild.core.encoding import digest
from rebuild.core.urls import source_url
from rebuild.listings.range_archive import _navigate, _nodes, _selector, read_archive_html
from rebuild.listings.range_http import SourceFailure


def _member_rows(reader, rule, response):
    marker = 'h1.' + rule['heading_class'] if 'heading_class' in rule else None
    if marker:
        headings = _nodes(reader, _selector(marker))
        if len(headings) != 1 or ' '.join(' '.join(headings[0]['text']).split()) != rule['heading']:
            raise SourceFailure('institution_roster_heading_mismatch')
    containers = _nodes(reader, _selector(rule['container']))
    if marker:
        boundary = reader.nodes.index(headings[0])
        containers = [node for node in reader.nodes[boundary + 1:] if any(node is item for item in containers)][:1]
    if len(containers) != 1:
        raise SourceFailure('institution_roster_container_unrecognized')
    parent = containers[0]
    if 'member_row' in rule:
        anchors = []
        for row in _nodes(reader, _selector(rule['member_row']), parent):
            links = _nodes(reader, _selector(rule['members']), row)
            if len(links) != 1:
                raise SourceFailure('ambiguous_institution_roster_row')
            anchors.extend(links)
    else:
        anchors = _nodes(reader, _selector(rule['members']), parent)
    for anchor in anchors:
        name = ' '.join(' '.join(anchor['text']).split())
        href = anchor['attrs'].get('href')
        if not href or len(href) > 2048 or not name or len(name) > 500:
            raise SourceFailure('unqualified_institution_roster_member')
        url = urljoin(response.url, href)
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'https') or parts.query or parts.fragment:
            raise SourceFailure('unqualified_institution_roster_member')
        # Legacy HTTP links identify listed members. They do not enroll acquisition hosts.
        source_url(parts._replace(scheme='https').geturl())
        if not re.fullmatch(rule['url_pattern'], url):
            raise SourceFailure('unqualified_institution_roster_member')
        yield url, name


def verified_members(response, rule):
    """Read the reviewed membership block from one exact official response."""
    reader = read_archive_html(response)
    records = {}
    for url, name in _member_rows(reader, rule, response):
        if url in records and records[url] != name:
            raise SourceFailure('ambiguous_institution_roster_member')
        records[url] = name
    if not 1 <= len(records) <= 2000:
        raise SourceFailure('institution_roster_empty_or_over_budget')
    return [{'url': url, 'name': name} for url, name in sorted(records.items())]


def scan_registry(root, fetch, rule):
    """Inventory one reviewed member block and retain its provenance for later archive qualification."""
    response = _navigate(fetch(root), rule['navigation'], fetch)
    records = verified_members(response, rule)
    return {'registry_rows': len(records), 'editions': [], 'publications': [], 'gaps': [
        {'reason': 'member_publication_archives_unqualified', 'url': response.url, 'scope': rule['scope']}
    ], 'directory_coverage': {'scope': rule['scope'], 'url': response.url, 'sha256': digest(response.raw),
                              'members': records}}
