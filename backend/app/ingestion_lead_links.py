"""Select one explicitly evidenced opening PDF without granting it document ownership."""
import hashlib
import json
import re
import sys
from datetime import datetime
from urllib.parse import quote, urljoin, urlsplit

from collectors.banks import normalized, public_url
from collectors.html_encoding import ArchivedHtmlBody
from .ingestion_html import scoped_html_projection
from .ingestion_opening_header import dated_notice_header


def opening_pdf_link(body, url, selector, encoding, section=None):
    """Bind a unique opening link to its exact bounded row and immutable HTML scope."""
    if not isinstance(body, bytes) or not isinstance(url, str) or not public_url(url):
        raise ValueError('Opening preview requires original public HTML')
    projection = lead_projection(body, url, selector, encoding, section)
    if 'menu_heading' in selector:
        from .ingestion_menu_detail import require_menu_detail
        require_menu_detail(projection, selector)
    selected = _opening_from_projection(projection, url)
    if 'menu_heading' in selector and selected.get('state') == 'pending':
        from collectors.association import notice_references
        notices = notice_references(selector['menu_heading'])
        header = selected['link']['dated_header']
        if notices and header is not None and notices != [header['notice_id']]:
            raise ValueError('Opening row conflicts with the observed menu edition heading')
    return selected


def _opening_from_projection(projection, url):
    if projection is None or len(projection['text']) > 100000:
        raise ValueError('Opening preview requires one bounded declared content area')
    links, pending, heading, gazette = [], [(projection['tree'], (), ())], '', False
    while pending:
        node, ancestors, locator = pending.pop()
        if isinstance(node, str):
            continue
        if re.fullmatch('h[1-6]', node['tag']):
            heading = normalized(_text(node)).strip()
        if node['tag'] == 'a' and 'href' in node['attributes']:
            literal = node['attributes']['href']
            target = quote(urljoin(url, literal), safe=":/?#[]@!$&'()*+,;=%")
            if public_url(target) and (urlsplit(target).path.casefold().endswith('.pdf')
                                       or node['attributes'].get('type') == 'application/pdf'):
                row = _opening_row(ancestors)
                if row is not None:
                    if any(re.search(r'\bdiario (?:oficial|da justica|do legislativo)\b', value)
                           for value in (normalized(_text(node)), heading, normalized(row['text']))):
                        gazette = True
                        continue
                    links.append({'url': target, 'literal': literal, 'label': _text(node),
                                  'row_text': row['text'], 'row_locator': list(row['locator']),
                                  'anchor_locator': list(locator), 'published_on': row['published_on'],
                                  'dated_header': row['dated_header']})
        if len(links) > 16:
            raise ValueError('Opening PDF preview has too many candidate links')
        pending.extend((child, (*ancestors, (node, locator)), (*locator, index))
                       for index, child in reversed(list(enumerate(node['children']))))
    if len(links) != 1:
        return {'state': 'unconfirmed', 'reason': 'gazette_unit_relationship_unconfirmed' if gazette else 'unique_opening_pdf_link_unconfirmed'}
    return {'state': 'pending', 'link': links[0]}


def section_lead_scope(context):
    """Require the persisted original section receipt before any runtime preview or permission replay."""
    if (not isinstance(context, dict) or not isinstance(context.get('definition'), dict)
            or not isinstance(context.get('record'), dict) or not isinstance(context['definition'].get('config'), dict)):
        raise ValueError('Invalid section lead context')
    reader = context['definition']['config'].get('record_reader', {})
    if not isinstance(reader, dict):
        raise ValueError('Invalid section lead reader')
    if reader.get('mode') != 'institution_sections':
        return None
    receipt = context['record'].get('listing_evidence')
    if (not isinstance(receipt, dict) or not {'url', 'sha256', 'archive_key', 'encoding_evidence', 'section_proof'} <= receipt.keys()
            or not isinstance(receipt['section_proof'], dict) or receipt['url'] != context['record'].get('url')):
        raise ValueError('Section runtime requires its original persisted archive and scoped proof')
    return {'source': context['definition'], 'record': context['record'], 'proof': receipt['section_proof']}


def lead_projection(body, url, selector, encoding, section=None):
    """Select the original declared body or one exactly proved section, with no fallback between them."""
    archived = ArchivedHtmlBody(body, encoding)
    if section is None:
        return scoped_html_projection(archived, url, selector)
    if not isinstance(section, dict) or set(section) != {'source', 'record', 'proof'}:
        raise ValueError('Invalid section preview scope')
    from .ingestion_section_scope import section_projection
    section_lead_scope({'definition': section['source'], 'record': section['record']})
    return section_projection(archived, section['source'], url, section['record'], section['proof'])


def section_preview_content(projection):
    """Retain only actual section headings and literal publication rows from the selected original tree."""
    from .ingestion_inspection_cpu import _links, _text
    headings, pending = [], [projection['tree']]
    while pending:
        node = pending.pop()
        if isinstance(node, str):
            continue
        if node['tag'] == 'h1':
            headings.append(_text(node))
        pending.extend(reversed(node['children']))
    if len(headings) > 20 or any(len(value) > 2000 for value in headings):
        raise ValueError('Section inspection headings exceed their bounded size')
    links = []
    _links(projection['tree'], projection['section']['url'], links, [])
    if len(links) > 512:
        raise ValueError('Section inspection links exceed their bounded size')
    return {'text': projection['text'], 'headings': headings, 'links': links,
            'encoding_evidence': projection['encoding_evidence']}


def _opening_row(ancestors):
    for node, locator in reversed(ancestors):
        if node['tag'] not in ('li', 'tr', 'article', 'p'):
            continue
        text = _text(node, own=True).strip(' \t\r\n,–—-')
        if not text and node['tag'] in ('li', 'tr', 'p'):
            anchors = [child for child in node['children'] if isinstance(child, dict) and child['tag'] == 'a']
            other = [child for child in node['children'] if not (isinstance(child, str) and not child.strip())
                     and not (isinstance(child, dict) and child['tag'] == 'a')]
            if len(anchors) == 1 and not other:
                literal = _text(anchors[0]).strip()
                if dated_notice_header(literal) is not None:
                    text = literal
        if not text or len(text) > 2000:
            continue
        dated = re.fullmatch(r'(\d{2}/\d{2}/\d{4}):\s*(.+)', text, re.S)
        published, label = None, text
        if dated is not None:
            try:
                published = datetime.strptime(dated[1], '%d/%m/%Y').date().isoformat()
            except ValueError:
                continue
            label = dated[2]
        header = dated_notice_header(label)
        if header is not None or normalized(label) in ('edital de abertura', 'edital de abertura do concurso publico'):
            return {'text': text, 'locator': locator, 'published_on': published, 'dated_header': header}
    return None


def _text(node, own=False):
    if isinstance(node, str):
        return node
    if own and node['tag'] in ('ul', 'ol', 'table', 'a'):
        return ''
    return ''.join(_text(child, own) for child in node['children'])



def read_section_input(path, digest):
    """Read one private bounded scope file only when its bytes match the supervised input digest."""
    if (not isinstance(path, str) or not path or not isinstance(digest, str)
            or re.fullmatch('[a-f0-9]{64}', digest) is None):
        raise ValueError('Invalid section preview input receipt')
    with open(path, 'rb') as handle:
        body = handle.read(1024 * 1024 + 1)
    if not 1 <= len(body) <= 1024 * 1024 or hashlib.sha256(body).hexdigest() != digest:
        raise ValueError('Section preview context failed its bounded digest validation')
    return json.loads(body)


def main():
    """Inspect one archived HTML scope inside the existing bounded CPU supervisor."""
    with open(sys.argv[1], 'rb') as handle:
        body = handle.read(5 * 1024 * 1024 + 1)
    from .ingestion_inspection_cpu import inspect_page
    selector, encoding = json.loads(sys.argv[3]), json.loads(sys.argv[4])
    if len(sys.argv) not in (5, 8) or len(sys.argv) == 8 and sys.argv[5] != '--section-file':
        raise ValueError('Invalid section preview command')
    section = read_section_input(sys.argv[6], sys.argv[7]) if len(sys.argv) == 8 else None
    projection = lead_projection(body, sys.argv[2], selector, encoding, section)
    result = {'opening': _opening_from_projection(projection, sys.argv[2]),
              'content': section_preview_content(projection) if section is not None else inspect_page(body, sys.argv[2], selector, encoding)}
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
