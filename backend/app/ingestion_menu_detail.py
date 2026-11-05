"""Qualify observed menu detail scopes before requesting a native opening-PDF preview."""
from collectors.banks import normalized
from collectors.html_encoding import ArchivedHtmlBody
from .ingestion_html import scoped_html_projection


def qualify_menu_detail(body, url, title, encoding):
    """Observe one bounded main/article and its unique exact edition heading and opening row."""
    if not isinstance(title, str) or not title.strip():
        raise ValueError('Menu detail requires its literal leaf title')
    from .ingestion_lead_links import _opening_from_projection
    from collectors.listing_records import ListingTree
    from collectors.html_encoding import strict_html
    from .ingestion_html import _scopes
    tree = ListingTree()
    archived = ArchivedHtmlBody(body, encoding)
    tree.feed(strict_html(archived))
    scopes = [(tag, node) for tag in ('main', 'article') for node in _scopes(tree.root, tag, None)]
    if len(scopes) != 1:
        return None
    matches = []
    for tag, _ in scopes:
        projection = scoped_html_projection(archived, url, {'html_tag': tag})
        headings, pending = [], [projection['tree']]
        while pending:
            node = pending.pop()
            if isinstance(node, str):
                continue
            if node['tag'] in ('h1', 'h2', 'h3'):
                from .ingestion_inspection_cpu import _text
                if normalized(_text(node)) == normalized(title):
                    headings.append(node['tag'])
            pending.extend(reversed(node['children']))
        selected = _opening_from_projection(projection, url)
        if len(headings) == 1 and selected['state'] == 'pending':
            from collectors.association import notice_references
            notices = notice_references(title)
            dated = selected['link']['dated_header']
            if dated is not None and notices and notices != [dated['notice_id']]:
                continue
            matches.append({'html_tag': tag, 'title_tag': headings[0], 'menu_heading': title})
    # Nested competing body scopes cannot choose the convenient interpretation.
    if len(matches) != 1:
        return None
    return matches[0]


def require_menu_detail(projection, selector):
    """Recheck the observed exact heading whenever its original archive authorizes a PDF link."""
    from .ingestion_inspection_cpu import _text
    title = selector.get('menu_heading')
    if not isinstance(title, str) or not title or selector.get('title_tag') not in ('h1', 'h2', 'h3'):
        raise ValueError('Invalid observed menu-detail heading')
    headings, pending = [], [projection['tree']]
    while pending:
        node = pending.pop()
        if isinstance(node, str):
            continue
        if node['tag'] == selector['title_tag'] and normalized(_text(node)) == normalized(title):
            headings.append(node)
        pending.extend(reversed(node['children']))
    if len(headings) != 1:
        raise ValueError('Observed menu-detail heading is absent or ambiguous')
