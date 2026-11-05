"""Read declared concurso-purpose menu branches without opening global navigation traversal."""
import hashlib
import json
import re
from urllib.parse import urljoin

from .banks import normalized, public_url
from .listing_records import Element, ListingTree, _hidden, _matches, validate_record_reader

PURPOSE = re.compile(r'^concursos?(?: publicos?)?(?: e processos seletivos)?(?: (?:em andamento|finalizados|encerrados|com inscricoes abertas|vigentes|abertos))?$')
IGNORED = {'footer', 'script', 'style', 'template', 'noscript', 'aside'}


def validate_menu_reader(config):
    """Require explicit structural scopes and replay-bound purpose labels for this protocol."""
    required = {'mode', 'root', 'branches', 'id_attribute'}
    if (not isinstance(config, dict) or not required <= set(config) or set(config) - required - {'membership_policy'}
            or config['mode'] != 'institution_menu' or not isinstance(config['branches'], list)
            or not 1 <= len(config['branches']) <= 10 or config['id_attribute'] != 'id'):
        raise ValueError('Invalid institution menu reader')
    if 'membership_policy' in config and (type(config['membership_policy']) is not int or config['membership_policy'] != 1):
        raise ValueError('Unsupported menu membership policy')
    _validate_selector(config['root'], ('ul', 'ol'))
    for branch in config['branches']:
        if not isinstance(branch, dict) or set(branch) != {'selector', 'purpose_text'}:
            raise ValueError('Invalid institution menu branch')
        _validate_selector(branch['selector'], ('li',))
        if (not isinstance(branch['purpose_text'], str) or not 1 <= len(branch['purpose_text']) <= 200
                or PURPOSE.fullmatch(normalized(branch['purpose_text'])) is None):
            raise ValueError('Menu branch has no explicit concurso purpose')


def _validate_selector(selector, tags):
    if (not isinstance(selector, dict) or selector.get('tag') not in tags
            or not set(selector) & {'id', 'class'} or 'attribute' in selector):
        raise ValueError('Menu scope needs a unique structural identity')
    validate_record_reader({'record': selector, 'link': {'tag': 'a'}})


def menu_nodes(root):
    """Traverse a bounded visible menu document; callers must explicitly qualify its scope."""
    pending, count = [(root, ())], 0
    while pending:
        node, ancestors = pending.pop()
        if node.tag in IGNORED or _hidden(node):
            continue
        count += 1
        if count > 10000 or len(ancestors) > 40:
            raise ValueError('Institution menu exceeds structural budget')
        yield node, ancestors
        pending.extend((child, (*ancestors, node)) for child in reversed(node.children) if isinstance(child, Element))


def own_anchor(node):
    """Resolve only the row's own anchor, excluding nested category lists and leaf rows."""
    pending, anchors = list(reversed(node.children)), []
    while pending:
        child = pending.pop()
        if not isinstance(child, Element) or child.tag in IGNORED or _hidden(child) or child.tag in ('ul', 'ol', 'li'):
            continue
        if child.tag == 'a':
            anchors.append(child)
        else:
            pending.extend(reversed(child.children))
    if len(anchors) != 1:
        raise ValueError('Institution menu own anchor is missing or ambiguous')
    return anchors[0]


def anchor_text(anchor):
    """Retain a link's own visible label without descendant menu text."""
    pending, parts = list(reversed(anchor.children)), []
    while pending:
        child = pending.pop()
        if isinstance(child, str):
            parts.append(child)
        elif child.tag not in IGNORED | {'ul', 'ol', 'li'} and not _hidden(child):
            pending.extend(reversed(child.children))
    text = ' '.join(''.join(parts).split())
    if not text or len(text) > 2000:
        raise ValueError('Institution menu label is missing or oversized')
    return text


def parse_menu_listing(body, source, url):
    """Emit same-namespace candidates and explicit rejected rows without claiming exhaustion."""
    if not isinstance(body, bytes) or len(body) > 10 * 1024 * 1024 or not isinstance(source, dict) or not public_url(url):
        raise ValueError('Invalid institution menu input')
    config = source['config']['record_reader']
    validate_menu_reader(config)
    tree = ListingTree()
    from collectors.html_encoding import strict_html
    tree.feed(strict_html(body))
    roots = [(node, ancestors) for node, ancestors in menu_nodes(tree.root) if _matches(node, config['root'])]
    if len(roots) != 1 or not any(node.tag == 'nav' or node.attrs.get('role') == 'navigation' for node in roots[0][1]):
        raise ValueError('Institution menu root is missing or ambiguous')
    nodes = list(menu_nodes(roots[0][0]))
    selected = _selected_branches(nodes, config['branches'])
    records, receipts, row_count = _menu_records(selected, config, source, url)
    if not records:
        raise ValueError('Institution menu has no permitted contextual rows')
    rejected = [item for item in receipts if 'reason' in item]
    from .institution_menu_proofs import menu_row_digest
    for record in records:
        record['menu_membership'] = {'policy': 1, 'semantic_digest': menu_row_digest(record['field_evidence']['menu_row'])}
    return records, {'count': row_count, 'raw_rows': row_count, 'unresolved_rows': len(rejected),
        'next_url': None, 'exhaustion': 'unknown', 'menu_receipt': {'scope': 'observed_menu_branches',
        'branches': config['branches'], 'rows': receipts, 'accepted_rows': len(records), 'rejected_rows': len(rejected),
        'institution_listing_complete': False}}


def _menu_records(selected, config, source, url):
    from .protocols import permitted_record_target
    records, receipts, seen_ids, row_count = [], [], set(), 0
    for branch, purpose in selected:
        for node, ancestors in menu_nodes(branch):
            if node.tag != 'li':
                continue
            row_count += 1
            if row_count > 500:
                raise ValueError('Institution menu exceeds row budget')
            record, receipt = _menu_row(node, ancestors, purpose, config, url)
            native = receipt['native_id']
            if native in seen_ids:
                raise ValueError('Institution menu reused a native row identity')
            seen_ids.add(native)
            if not public_url(record['url']) or not permitted_record_target(source, record['url'], record['record_type']):
                receipt['reason'] = 'non_public_target' if not public_url(record['url']) else 'out_of_namespace'
            else:
                records.append(record)
            receipts.append(receipt)
    return records, receipts, row_count


def _selected_branches(nodes, specifications):
    selected = []
    for specification in specifications:
        matches = [(node, ancestors) for node, ancestors in nodes if _matches(node, specification['selector'])]
        if len(matches) != 1:
            raise ValueError('Institution menu purpose branch is missing or ambiguous')
        node, ancestors = matches[0]
        if normalized(anchor_text(own_anchor(node))) != normalized(specification['purpose_text']):
            raise ValueError('Institution menu purpose text changed')
        for chosen, _, trail in selected:
            if any(parent is chosen for parent in ancestors) or any(parent is node for parent in trail) or chosen is node:
                raise ValueError('Institution menu purpose branches overlap')
        selected.append((node, specification['purpose_text'], ancestors))
    return [(node, purpose) for node, purpose, _ in selected]


def _candidate_label(title):
    from .association import notice_references
    text = normalized(title)
    if re.search(r'\b(?:concurso publico|edital|processo seletivo)\b', text):
        return True
    return re.match(r'^concursos?\b', text) is not None and bool(notice_references(re.sub(r'^concursos\b', 'concurso', text)))


def _menu_row(node, ancestors, purpose, config, url):
    anchor = own_anchor(node)
    literal = anchor.attrs.get('href')
    if not isinstance(literal, str) or not literal or len(literal) > 16384:
        raise ValueError('Institution menu row has no literal target')
    title, target = anchor_text(anchor), urljoin(url, literal)
    native = node.attrs.get(config['id_attribute'])
    if not isinstance(native, str) or not 1 <= len(native) <= 200 or any(char.isspace() for char in native):
        raise ValueError('Institution menu native identity is invalid')
    children = any(child.tag == 'li' for child, _ in list(menu_nodes(node))[1:])
    candidate = not children and _candidate_label(title)
    locator = {'native_id': native}
    labels = [anchor_text(own_anchor(parent)) for parent in ancestors if parent.tag == 'li']
    proof = {'native_id': native, 'label': title, 'literal': literal, 'url': target, 'purpose_text': purpose,
             'ancestor_labels': labels, 'row_kind': 'candidate' if candidate else 'navigation'}
    record = {'record_key': hashlib.sha256(json.dumps(locator, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
        'record_type': 'contest_candidate' if candidate else 'navigation', 'record_locator': locator,
        'title': title, 'url': target, 'institution': None, 'published_at': None, 'original_published_at': None,
        'excerpt': title, 'page': None, 'contest_metadata': {}, 'observed_links': [{'url': target, 'label': title}],
        'source_record_url': url, 'authority_claim': {}, 'field_evidence': {'menu_row': proof}}
    return record, proof.copy()
