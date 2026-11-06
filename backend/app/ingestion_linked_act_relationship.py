"""Replay explicit source-page relationships to exact linked final acts."""
import re
from urllib.parse import urljoin, urlsplit

from collectors.archive import read_public_archive
from collectors.banks import normalized, public_url
from collectors.html_encoding import ArchivedHtmlBody
from .ingestion_html import scoped_html_projection
from .ingestion_inspection_cpu import _text
from .ingestion_storage import identity
from .notice_details import canonical_notice_id


_REFERENCE = re.compile(r'\b(?:regido|regulado|referente|relativo)\s+(?:pelo|pela|ao|a)\s+'
                        r'edital(?:\s+geral)?(?:\s+de\s+(?:abertura|concurso\s+publico))?\s*'
                        r'(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})\b')
_FINAL = re.compile(r'\bhomolog(?:a|acao)\s+(?:o\s+|do\s+)?resultado\s+final\s+do\s+concurso\s+publico\b')


def linked_homologation(context, notice, link):
    """Return an archived, explicitly related link as an unowned preview candidate."""
    if not isinstance(context, dict) or not isinstance(link, dict) or not isinstance(notice, str):
        raise ValueError('Invalid linked act relationship input')
    edition = canonical_notice_id(notice)
    inspection = context['inspection']
    if edition is None or not isinstance(inspection, dict):
        return None
    if (inspection.get('url') != context['record']['url']
            or inspection.get('reader_revision') != context['reader_revision']
            or inspection.get('definition_hash') != identity(context['definition'])):
        return None
    links = inspection.get('links')
    if not isinstance(links, list) or len(links) > 512 or links.count(link) != 1:
        return None
    if (not isinstance(link.get('literal'), str) or not isinstance(link.get('url'), str)
            or not isinstance(link.get('title'), str) or not public_url(link['url'])
            or urljoin(inspection['url'], link['literal']) != link['url']
            or not urlsplit(link['url']).path.casefold().endswith('.pdf')):
        return None
    _, body = read_public_archive(inspection['archive_key'], inspection['sha256'], 5 * 1024 * 1024)
    projection = scoped_html_projection(ArchivedHtmlBody(body, inspection['encoding_evidence']),
                                        inspection['url'], inspection['selector'])
    if projection is None or len(projection['text']) > 100000:
        return None
    matches = _relationships(projection['tree'], inspection['url'], edition)
    if len(matches) != 1 or matches[0]['literal'] != link['literal'] or matches[0]['title'] != link['title']:
        return None
    return {**matches[0], 'notice_id': edition, 'url': link['url'],
            'inspection_sha256': inspection['sha256'], 'archive_key': inspection['archive_key'],
            'inspection_url': inspection['url'], 'selector': inspection['selector'],
            'encoding_evidence': inspection['encoding_evidence'], 'source_id': context['source_id'],
            'record_key': context['record_key'], 'record_revision': context['record_revision'],
            'reader_revision': context['reader_revision'], 'definition_hash': identity(context['definition']),
            'link': link}


def _relationships(tree, base, edition):
    matches, pending = [], [(tree, ())]
    while pending:
        parent, locator = pending.pop()
        if isinstance(parent, str):
            continue
        children = [(i, child) for i, child in enumerate(parent['children']) if not isinstance(child, str) or child.strip()]
        for offset, (index, child) in enumerate(children):
            if isinstance(child, str):
                continue
            pending.append((child, (*locator, index)))
            if child['tag'] != 'p' or offset == 0:
                continue
            previous_index, previous = children[offset - 1]
            if not isinstance(previous, dict) or previous['tag'] != 'p':
                continue
            paragraph = _text(previous).strip()
            folded = normalized(' '.join(paragraph.split()))
            references = [canonical_notice_id('/'.join(pair)) for pair in _REFERENCE.findall(folded)]
            if len(paragraph) > 4000 or references != [edition] or not _FINAL.search(folded):
                continue
            anchors, nodes = [], [child]
            while nodes:
                node = nodes.pop()
                if isinstance(node, str):
                    continue
                if node['tag'] == 'a':
                    anchors.append(node)
                nodes.extend(node['children'])
            if len(anchors) != 1:
                continue
            anchor = anchors[0]
            literal, title = anchor['attributes'].get('href'), _text(anchor).strip()
            if (not isinstance(literal, str) or not _FINAL.search(normalized(' '.join(title.split())))
                    or not public_url(urljoin(base, literal))
                    or not urlsplit(urljoin(base, literal)).path.casefold().endswith('.pdf')):
                continue
            matches.append({'paragraph': paragraph, 'paragraph_locator': [*locator, previous_index],
                            'attachment_locator': [*locator, index], 'literal': literal, 'title': title})
    return matches


def replay_linked_homologation(context, notice, link, proof):
    """Recompute a relationship against current context and the original verified bytes."""
    if not isinstance(proof, dict):
        raise ValueError('Invalid linked act relationship proof')
    current = linked_homologation(context, notice, link)
    return current is not None and current == proof


def recorded_homologation(context, notice, link):
    """Use structural evidence captured by the supervised source-page inspection."""
    if not isinstance(context, dict) or not isinstance(notice, str) or not isinstance(link, dict):
        raise ValueError('Invalid recorded linked act relationship')
    edition = canonical_notice_id(notice)
    inspection = context.get('inspection')
    if (edition is None or not isinstance(inspection, dict)
            or inspection.get('url') != context['record']['url']
            or inspection.get('reader_revision') != context['reader_revision']
            or inspection.get('definition_hash') != identity(context['definition'])):
        return None
    links = inspection.get('links')
    if not isinstance(links, list) or len(links) > 512 or links.count(link) != 1:
        return None
    matches = []
    for item in links:
        adjacent = item.get('adjacent_paragraph')
        if not isinstance(adjacent, dict) or set(adjacent) != {'text', 'paragraph_locator', 'attachment_locator'}:
            continue
        paragraph, before, after = adjacent['text'], adjacent['paragraph_locator'], adjacent['attachment_locator']
        if (not isinstance(paragraph, str) or not 0 < len(paragraph) <= 4000
                or not isinstance(before, list) or not isinstance(after, list) or not before or not after
                or any(type(n) is not int or n < 0 for n in before + after)
                or before[:-1] != after[:-1] or before[-1] >= after[-1]):
            continue
        literal, url, title = item.get('literal'), item.get('url'), item.get('title')
        if (not isinstance(literal, str) or not isinstance(url, str) or not isinstance(title, str)
                or not public_url(url) or urljoin(inspection['url'], literal) != url
                or not urlsplit(url).path.casefold().endswith('.pdf')):
            continue
        folded = normalized(' '.join(paragraph.split()))
        references = [canonical_notice_id('/'.join(pair)) for pair in _REFERENCE.findall(folded)]
        if references == [edition] and _FINAL.search(folded) and _FINAL.search(normalized(' '.join(title.split()))):
            matches.append(item)
    if matches != [link]:
        return None
    adjacent = link['adjacent_paragraph']
    return {'paragraph': adjacent['text'], 'paragraph_locator': adjacent['paragraph_locator'],
            'attachment_locator': adjacent['attachment_locator'], 'literal': link['literal'], 'title': link['title'],
            'notice_id': edition, 'url': link['url'], 'inspection_sha256': inspection['sha256'],
            'archive_key': inspection['archive_key'], 'inspection_url': inspection['url'],
            'selector': inspection['selector'], 'encoding_evidence': inspection['encoding_evidence'],
            'source_id': context['source_id'], 'record_key': context['record_key'],
            'record_revision': context['record_revision'], 'reader_revision': context['reader_revision'],
            'definition_hash': identity(context['definition']), 'link': link}
