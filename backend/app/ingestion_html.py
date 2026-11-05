"""Version declared HTML content without confusing publisher navigation with concurso evidence."""
import json
import re
from urllib.parse import urljoin

from collectors.banks import public_url
from collectors.listing_records import Element, ListingTree
from .ingestion_storage import encode, transaction
from .ingestion_work import begin_association, complete_association, continue_association, execution_context

HTML_POLICY = 2


def current_html_projection(projection):
    """Require a declared body interpreted with the current supported decoding policy."""
    from collectors.html_encoding import current_decoding_identity
    return (isinstance(projection, dict) and projection.get('kind') == 'declared_html_body'
            and projection.get('policy_version') == HTML_POLICY
            and current_decoding_identity(projection.get('html_decoding')))


def scoped_html_projection(body, url, config):
    """Normalize only an explicitly declared unique body, retaining tables, dates and ordered links."""
    if not isinstance(body, bytes) or not 1 <= len(body) <= 10 * 1024 * 1024 or not public_url(url) or not isinstance(config, dict):
        raise ValueError('Invalid declared HTML document')
    tag, class_name = config.get('html_tag'), config.get('html_class')
    if tag is None and class_name is None:
        return None
    if tag not in (None, 'main', 'article', 'section', 'div') or class_name is not None and (not isinstance(class_name, str) or not class_name.strip()):
        raise ValueError('Invalid declared HTML body selector')
    from collectors.documents import decode_html
    text, damaged = decode_html(body)
    if damaged:
        raise ValueError('Declared HTML body has damaged character decoding')
    parser = ListingTree()
    parser.feed(text)
    scopes = _scopes(parser.root, tag if tag is not None else 'div', class_name)
    if len(scopes) != 1:
        raise ValueError('Declared HTML body is missing or ambiguous')
    tree = _project(scopes[0])
    parts, links = [], []
    _content(tree, url, parts, links)
    content = '\n'.join(line.strip() for line in ''.join(parts).splitlines() if line.strip())
    if not content:
        raise ValueError('Declared HTML body is empty')
    from collectors.html_encoding import decoding_identity
    projection = {'html_decoding': decoding_identity(body), 'kind': 'declared_html_body', 'policy_version': HTML_POLICY, 'tree': tree,
                  'text': content, 'links': links, 'selector': {'tag': tag, 'class': class_name}}
    encode(projection)
    return projection


def _visible(node):
    # A publication's own header/footer can contain its issuer or legal date; the declared body separates site chrome.
    return (node.tag not in ('script', 'style', 'template', 'noscript') and 'hidden' not in node.attrs
            and node.attrs.get('aria-hidden') != 'true' and not (node.tag == 'input' and node.attrs.get('type') == 'hidden'))


def _scopes(root, tag, class_name):
    matches, pending = [], [root]
    while pending:
        node = pending.pop()
        if not _visible(node):
            continue
        if node.tag == tag and (class_name is None or class_name in node.attrs.get('class', '').split()):
            matches.append(node)
        pending.extend(child for child in reversed(node.children) if isinstance(child, Element))
    return matches


def _project(node, preserve=False):
    if isinstance(node, str):
        return node if preserve else re.sub(r'\s+', ' ', node)
    if not _visible(node):
        return None
    children = [_project(child, preserve or node.tag == 'pre') for child in node.children]
    return {'tag': node.tag, 'attributes': node.attrs, 'children': [child for child in children if child is not None and child != '']}


def _content(node, url, parts, links):
    if isinstance(node, str):
        parts.append(node)
        return
    if node['tag'] == 'a' and 'href' in node['attributes']:
        links.append({'url': urljoin(url, node['attributes']['href']), 'literal': node['attributes']['href']})
    if node['tag'] in ('p', 'div', 'article', 'section', 'tr', 'li', 'h1', 'h2', 'h3', 'table', 'br'):
        parts.append('\n')
    if node['tag'] in ('td', 'th'):
        parts.append('\t')
    for child in node['children']:
        _content(child, url, parts, links)
    if node['tag'] in ('p', 'div', 'article', 'section', 'tr', 'li', 'h1', 'h2', 'h3', 'table'):
        parts.append('\n')


def reconcile_html(repo, job):
    """Apply a stored declared-body projection without running PDF extraction or following its links."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid HTML reconciliation job')
    with transaction(repo) as db:
        execution = begin_association(repo, job, connection=db)
        _, association = execution_context(db, job, execution['id'])
        projection = _projection(db, association['resource_key'], execution['input']['semantic_generation'])
        if not current_html_projection(projection):
            return continue_association(repo, job, execution['id'], 'ingestion_reconcile',
                                        'declared_html_body_reader_required', connection=db)
        return complete_association(repo, job, execution['id'], {'digest': execution['input']['document']['sha256'],
            'semantic_generation': execution['input']['semantic_generation'], 'content_kind': 'html',
            'validation': {'stage': 'complete', 'scope': 'declared_html_body', 'policy_version': HTML_POLICY}}, connection=db)


def _projection(db, resource, generation):
    row = db.execute('SELECT payload FROM resource_semantics WHERE resource_key=? AND generation=?', (resource, generation)).fetchone()
    if row is None:
        raise ValueError('Missing immutable HTML semantic input')
    return json.loads(row['payload'])
