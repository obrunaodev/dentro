"""Read explicit institutional category edges separately from single-edition document hubs."""
import hashlib
import json
import re
from urllib.parse import urljoin

from .banks import normalized, public_url
from .html_encoding import strict_html
from .institution_menus import anchor_text, menu_nodes
from .listing_records import Element, ListingTree, _matches, _text, validate_record_reader

MODE = 'institution_hierarchy'
DOCUMENTS = re.compile(r'^editais e (?:demais )?documentos(?: do concurso)?$')


def validate_hierarchy_reader(config):
    """Require observed content identity and a semantic current-page purpose boundary."""
    if (not isinstance(config, dict) or set(config) != {'mode', 'content', 'purpose'}
            or config['mode'] != MODE or not isinstance(config['content'], dict)
            or config['content'].get('tag') not in ('div', 'section', 'main', 'article')
            or not set(config['content']) & {'id', 'class'}
            or config['purpose'] != {'tag': 'span', 'where': {'aria-current': 'page'}}):
        raise ValueError('Invalid institutional hierarchy reader')
    validate_record_reader({'record': config['content'], 'link': {'tag': 'a'}})


def hierarchy_scope(body, config):
    """Resolve one visible content scope associated with its current-page breadcrumb."""
    validate_hierarchy_reader(config)
    tree = ListingTree()
    tree.feed(strict_html(body))
    nodes = list(menu_nodes(tree.root))
    scopes = [(node, trail) for node, trail in nodes if _matches(node, config['content'])]
    if len(scopes) != 1:
        raise ValueError('institution_hierarchy_content_ambiguous')
    scope, trail = scopes[0]
    sections = [node for node in trail if node.tag in ('main', 'article', 'section')]
    if not sections:
        raise ValueError('institution_hierarchy_purpose_scope_unconfirmed')
    purposes = [node for node, _ in menu_nodes(sections[-1]) if _matches(node, config['purpose'])]
    if len(purposes) != 1 or not re.match(r'^concursos?(?: publicos?)?(?:\s|$)', normalized(_text(purposes[0]))):
        raise ValueError('institution_hierarchy_purpose_unconfirmed')
    return scope, _text(purposes[0])


def parse_hierarchy_listing(body, source, url):
    """Emit navigation or one locally evidenced edition without inferring publication identity."""
    if not isinstance(body, bytes) or len(body) > 5 * 1024 * 1024 or not isinstance(source, dict) or not public_url(url):
        raise ValueError('Invalid institutional hierarchy input')
    scope, purpose = hierarchy_scope(body, source['config']['record_reader'])
    children = [node for node in scope.children if isinstance(node, Element)]
    titles = [node for node in children if node.tag == 'p'
              and re.match(r'^(?:\d+[º°o]?\s+)?concursos? publicos?\b', normalized(_text(node)))]
    if titles:
        pairs, kind = _hub(children, titles), 'contest_candidate'
    else:
        pairs, kind = _directory(scope), 'navigation'
    from .protocols import permitted_record_target
    rows, proofs = [], []
    for title, anchor in pairs:
        if not isinstance(title, str) or not 1 <= len(title) <= 2000:
            raise ValueError('institution_hierarchy_title_size_invalid')
        literal = anchor.attrs.get('href')
        if not isinstance(literal, str) or not literal or len(literal) > 16384:
            raise ValueError('institution_hierarchy_target_invalid')
        target = urljoin(url, literal)
        native = anchor.attrs.get('id')
        if native is not None and (not 1 <= len(native) <= 200 or any(char.isspace() for char in native)):
            raise ValueError('institution_hierarchy_native_identity_invalid')
        proof = {'title': title, 'label': anchor_text(anchor), 'literal': literal, 'url': target,
                 'native_id': native, 'purpose': purpose, 'shape': kind}
        if not public_url(target) or not permitted_record_target(source, target, kind):
            proof['reason'] = 'non_public_target' if not public_url(target) else 'out_of_namespace'
        else:
            rows.append(_record(url, proof, kind))
        proofs.append(proof)
    if len({row['record_key'] for row in rows}) != len(rows):
        raise ValueError('institution_hierarchy_duplicate_identity')
    if len(json.dumps(proofs, ensure_ascii=False).encode()) > 256 * 1024:
        raise ValueError('institution_hierarchy_row_evidence_budget_exhausted')
    return rows, {'count': len(pairs), 'raw_rows': len(pairs), 'unresolved_rows': len(pairs) - len(rows),
        'next_url': None, 'exhaustion': 'unknown', 'hierarchy_receipt': {'shape': kind, 'purpose': purpose,
            'rows': proofs, 'institution_listing_complete': False},
        'hierarchy_edges': [row for row in rows if kind == 'navigation']}


def _directory(scope):
    anchors = [node for node, _ in menu_nodes(scope) if node.tag == 'a']
    if not 1 <= len(anchors) <= 50:
        raise ValueError('institution_hierarchy_category_count_invalid')
    for anchor in anchors:
        headings = [node for node, _ in menu_nodes(anchor) if node.tag in ('h1', 'h2', 'h3')]
        if len(headings) != 1 or normalized(_text(headings[0])) != normalized(_text(anchor)):
            raise ValueError('institution_hierarchy_category_structure_unconfirmed')
    return [(_text(anchor), anchor) for anchor in anchors]


def _hub(children, titles):
    if len(titles) != 1:
        raise ValueError('institution_hierarchy_multiple_edition_titles')
    position = children.index(titles[0])
    if position + 1 == len(children) or children[position + 1].tag not in ('ul', 'ol'):
        raise ValueError('institution_hierarchy_document_list_unconfirmed')
    links = [node for node, _ in menu_nodes(children[position + 1]) if node.tag == 'a'
             and DOCUMENTS.fullmatch(normalized(anchor_text(node)))]
    if len(links) != 1:
        raise ValueError('institution_hierarchy_document_link_ambiguous')
    return [(_text(titles[0]), links[0])]


def _record(url, proof, kind):
    # Unnumbered hubs often expose no native ID. Their literal linked resource is
    # the local identity; edition identity remains explicitly unknown until inspection.
    locator = {'parent': url, 'native_id': proof['native_id'], 'target': proof['url']}
    key = hashlib.sha256((url + '\n' + (proof['native_id'] or proof['url'])).encode()).hexdigest()
    return {'record_key': key, 'record_type': kind, 'record_locator': locator,
        'title': proof['title'], 'url': proof['url'], 'institution': None,
        'published_at': None, 'original_published_at': None, 'excerpt': proof['title'],
        'page': None, 'contest_metadata': {}, 'authority_claim': {},
        'observed_links': [{'url': proof['url'], 'label': proof['label']}],
        'source_record_url': url, 'field_evidence': {'hierarchy_row': proof}}
