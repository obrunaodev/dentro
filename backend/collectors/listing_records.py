"""Extract typed listing rows without treating navigation links as concurso evidence."""
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

KINDS = ('navigation', 'listing', 'contest_candidate', 'publication', 'attachment', 'unresolved')
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}
IGNORED = {'nav', 'header', 'footer', 'script', 'style', 'template', 'noscript'}


@dataclass
class Element:
    tag: str
    attrs: dict
    children: list = field(default_factory=list)


class ListingTree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Element('document', {})
        self.stack, self.nodes = [self.root], 0

    def handle_starttag(self, tag, attrs):
        self.nodes += 1
        if self.nodes > 30000 or len(self.stack) > 128:
            raise ValueError('Listing structure exceeds the bounded reader size')
        node = Element(tag, {name: '' if value is None else value for name, value in attrs})
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _hidden(node):
    return ('hidden' in node.attrs or node.attrs.get('aria-hidden') == 'true'
            or re.search(r'(?:display\s*:\s*none|visibility\s*:\s*hidden)', node.attrs.get('style', ''), re.I) is not None)


def elements(node):
    """Traverse visible content while excluding site navigation and noncontent elements."""
    if node.tag in IGNORED or _hidden(node):
        return
    yield node
    for child in node.children:
        if isinstance(child, Element):
            yield from elements(child)


def _text(node):
    if node.tag in IGNORED or _hidden(node):
        return ''
    return ' '.join(' '.join(child if isinstance(child, str) else _text(child)
                             for child in node.children).split())


def _matches(node, selector):
    return (('tag' not in selector or node.tag == selector['tag'])
            and ('class' not in selector or selector['class'] in node.attrs.get('class', '').split())
            and ('id' not in selector or node.attrs.get('id') == selector['id'])
            and all(node.attrs.get(key) == value for key, value in selector.get('where', {}).items()))


def _value(node, selector):
    matches = [node] if set(selector) == {'attribute'} else [item for item in elements(node) if _matches(item, selector)]
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError('Configured listing field is ambiguous')
    value = matches[0].attrs.get(selector['attribute']) if 'attribute' in selector else _text(matches[0])
    return value.strip() if isinstance(value, str) and value.strip() else None


def validate_record_reader(config):
    """Validate structural selectors and reject executable or ambiguous reader configuration."""
    if isinstance(config, dict) and config.get('mode') == 'auxiliary_event':
        from .auxiliary_event_protocol import validate_auxiliary_reader
        return validate_auxiliary_reader(config)
    if isinstance(config, dict) and config.get('mode') == 'institution_sections':
        from .institution_sections import validate_sections_reader
        return validate_sections_reader(config)
    if isinstance(config, dict) and config.get('mode') == 'institution_hierarchy':
        from .institution_hierarchy import validate_hierarchy_reader
        return validate_hierarchy_reader(config)
    if isinstance(config, dict) and config.get('mode') == 'institution_menu':
        from .institution_menus import validate_menu_reader
        return validate_menu_reader(config)
    if not isinstance(config, dict) or set(config) - {'record', 'fields', 'link', 'self_link', 'id_attribute', 'kind', 'end', 'end_text', 'empty', 'pagination_scope', 'pagination_next', 'pagination_end', 'pagination_total', 'pagination_total_label', 'literal_link'}:
        raise ValueError('Invalid record reader configuration')
    if ('pagination_scope' in config) != ('pagination_next' in config):
        raise ValueError('Pagination requires a scope and a next-link selector')
    if 'pagination_end' in config and 'pagination_scope' not in config:
        raise ValueError('Pagination terminal evidence requires a scope')
    if ('pagination_total' in config) != ('pagination_total_label' in config):
        raise ValueError('Pagination total requires its literal label')
    if 'pagination_total_label' in config and (not isinstance(config['pagination_total_label'], str)
            or not config['pagination_total_label'].strip() or len(config['pagination_total_label']) > 200):
        raise ValueError('Invalid pagination total label')
    if 'end_text' in config and ('end' not in config or not isinstance(config['end_text'], str)
            or not config['end_text'].strip() or len(config['end_text']) > 200):
        raise ValueError('Invalid literal listing end evidence')
    if 'self_link' in config and type(config['self_link']) is not bool:
        raise ValueError('Invalid single-page record flag')
    self_link = config.get('self_link') is True
    if 'literal_link' in config:
        from .literal_event_links import validate_literal_link
        validate_literal_link(config['literal_link'])
        if self_link or config.get('kind') not in ('publication','attachment'):
            raise ValueError('Literal downloads require publication or attachment records')
    if (not {'record'} <= config.keys() or not self_link and 'link' not in config
            or config.get('kind', 'unresolved') not in KINDS):
        raise ValueError('Record reader needs a record boundary and primary link')
    fields = config.get('fields', {})
    if not isinstance(fields, dict) or set(fields) - {'title', 'institution', 'published_at', 'notice_id', 'status_text',
            'institution_id', 'jurisdiction', 'branch', 'state', 'municipality_id', 'publisher_role', 'original_published_at'}:
        raise ValueError('Invalid record metadata fields')
    if ('literal_link' in config and config['kind']=='publication'
            and 'date_pattern' not in config['literal_link'] and 'published_at' not in fields):
        raise ValueError('Literal publication reader requires an observed date mapping')
    if self_link and ('link' in config or 'title' not in fields or config.get('kind', 'unresolved') not in ('contest_candidate', 'unresolved')):
        raise ValueError('Single-page records require an explicit title and no primary link selector')
    selectors = [config['record'], *fields.values()] + ([config['link']] if 'link' in config else [])
    selectors += [config[key] for key in ('end', 'empty', 'pagination_scope', 'pagination_next', 'pagination_end', 'pagination_total') if key in config]
    for selector in selectors:
        if not isinstance(selector, dict) or not selector or set(selector) - {'tag', 'class', 'id', 'attribute', 'where'}:
            raise ValueError('Invalid listing structural selector')
        for key, value in selector.items():
            if key == 'where':
                if (not isinstance(value, dict) or not 1 <= len(value) <= 8
                        or any(not isinstance(name, str) or not re.fullmatch('[a-z][a-z0-9:_-]{0,79}', name)
                               or not isinstance(literal, str) or not literal.strip() or len(literal) > 200
                               for name, literal in value.items())):
                    raise ValueError('Invalid literal listing attribute predicate')
                continue
            if not isinstance(value, str) or not value or len(value) > 160 or any(char.isspace() for char in value):
                raise ValueError('Invalid listing selector value')
            if key in ('tag', 'attribute') and not re.fullmatch('[a-z][a-z0-9:_-]*', value):
                raise ValueError('Invalid listing element or attribute name')
    if any('attribute' in config[key] for key in ('record', 'link', 'end', 'empty', 'pagination_scope', 'pagination_next', 'pagination_end', 'pagination_total') if key in config):
        raise ValueError('Listing boundaries must match elements, not field values')
    if not set(config['record']) & {'tag', 'class', 'id'} or not self_link and not set(config['link']) & {'tag', 'class', 'id'}:
        raise ValueError('Records and links need explicit structural boundaries')
    if 'id_attribute' in config and (not isinstance(config['id_attribute'], str)
            or not re.fullmatch('[a-z][a-z0-9:_-]*', config['id_attribute'])):
        raise ValueError('Invalid native record identity attribute')


def _record(node, config, url):
    fields = {key: _value(node, selector) for key, selector in config.get('fields', {}).items()}
    literal=None
    if 'literal_link' in config:
        from .literal_event_links import literal_pdf_link
        raw=_value(node,{**config['link'],'attribute':config['literal_link']['attribute']})
        target,literal=literal_pdf_link(raw,config['literal_link'],url)
    else:
        primary = url if config.get('self_link') is True else _value(node, {**config['link'], 'attribute': 'href'})
        if primary is None:
            raise ValueError('Configured listing record has no primary link')
        target = urljoin(url, primary)
    published=_published_date(fields.get('published_at'))
    evidence={key: {'selector':config['fields'][key],'literal':value} for key,value in fields.items() if value is not None}
    if literal is not None:
        evidence['url']=literal
        if 'date' in literal:
            if fields.get('published_at') is not None and published!=literal['date']['iso']:
                raise ValueError('Visible publication date conflicts with literal URL date')
            published=literal['date']['iso']
            evidence['url_date']=literal['date']
        if config['kind']=='publication' and published is None:
            raise ValueError('Literal publication has no valid observed date')
    title = fields.get('title')
    if title is None and config.get('self_link') is not True:
        title = _value(node, config['link'])
    if title is None:
        raise ValueError('Configured listing record has no title')
    native = node.attrs.get(config['id_attribute']) if 'id_attribute' in config else None
    metadata = {key: fields[key] for key in ('notice_id', 'status_text') if fields.get(key) is not None}
    locator = {'native_id': native} if native else {'url': target, 'institution': fields.get('institution'),
        'notice_id': fields.get('notice_id'), 'published_at': published if literal is not None else fields.get('published_at'), 'title': title}
    key = hashlib.sha256(json.dumps(locator, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    # A configured callback is the acquisition target; its href may be unrelated navigation.
    links = [{'url':target,'label':title}] if literal is not None else _observed_links(node, url)
    return {'record_key': key, 'record_type': config.get('kind', 'unresolved'),
            'record_locator': locator, 'title': title, 'url': target,
            'institution': fields.get('institution'), 'published_at': published,
            'original_published_at': _published_date(fields.get('original_published_at')),
            'excerpt': _text(node), 'page': None, 'contest_metadata': metadata,
            'observed_links': links, 'source_record_url': url,
            'authority_claim': {key: fields[key] for key in ('institution_id', 'jurisdiction', 'branch', 'state', 'municipality_id', 'publisher_role')
                                if fields.get(key) is not None},
            'field_evidence': evidence}


def _observed_links(root, url):
    links, pending = [], [(root, ())]
    while pending:
        node, ancestors = pending.pop()
        if node.tag in IGNORED or _hidden(node):
            continue
        if node.tag == 'a' and isinstance(node.attrs.get('href'), str):
            link = {'url': urljoin(url, node.attrs['href']), 'label': _text(node)}
            if urlsplit(link['url']).path.lower().endswith('.pdf') or node.attrs.get('type') == 'application/pdf':
                scope = next((parent for parent in reversed(ancestors) if parent.tag in ('article', 'li', 'tr')), node)
                anchors = [item for item in elements(scope) if item.tag == 'a' and 'href' in item.attrs]
                if len(anchors) == 1 and anchors[0] is node:
                    dates = [item for item in elements(scope) if item.tag == 'time' and item.attrs.get('itemprop') == 'datePublished']
                    if len(dates) > 8:
                        raise ValueError('Attachment publication markers exceed bounded evidence')
                    if dates:
                        link['publication_markers'] = [{'attributes': {key: item.attrs[key] for key in ('itemprop', 'datetime') if key in item.attrs},
                                                       'text': _text(item)} for item in dates]
            links.append(link)
        pending.extend((child, (*ancestors, node)) for child in reversed(node.children) if isinstance(child, Element))
    return links


def _published_date(value):
    if value is None:
        return None
    for pattern in ('%Y-%m-%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(value[:10], pattern).date().isoformat()
        except ValueError:
            continue
    return None


def parse_record_listing(body, source, url):
    """Return contextual records and positive terminal evidence for one configured HTML page."""
    from .protocols import permitted_listing, permitted_record_target
    if not isinstance(body, bytes) or not isinstance(source, dict) or not isinstance(url, str):
        raise ValueError('Invalid typed HTML listing input')
    from .html_error import is_error_page
    if is_error_page(body):
        raise ValueError('Publisher returned an error page')
    config = source['config']['record_reader']
    if config.get('mode') == 'institution_sections':
        from .institution_sections import parse_sections_listing
        return parse_sections_listing(body, source, url)
    if config.get('mode') == 'institution_hierarchy':
        from .institution_hierarchy import parse_hierarchy_listing
        return parse_hierarchy_listing(body, source, url)
    if config.get('mode') == 'institution_menu':
        from .institution_menus import parse_menu_listing
        return parse_menu_listing(body, source, url)
    validate_record_reader(config)
    tree = ListingTree()
    from collectors.html_encoding import strict_html
    tree.feed(strict_html(body))
    scope = {key: source['config'][name] for key, name in (('tag', 'listing_tag'), ('class', 'listing_class'))
             if name in source['config']}
    if not scope:
        raise ValueError('Typed listing requires a configured content boundary')
    roots = [item for item in elements(tree.root) if _matches(item, scope)]
    if not roots:
        raise ValueError('Configured listing body was not found')
    if len(roots) != 1:
        raise ValueError('Configured listing body is ambiguous')
    nodes = [item for root in roots for item in elements(root)]
    containers = [item for item in nodes if _matches(item, config['record'])]
    if config.get('self_link') is True and len(containers) != 1:
        raise ValueError('Single-page reader requires exactly one content record')
    if any(any(_matches(child, config['record']) for child in list(elements(item))[1:]) for item in containers):
        raise ValueError('Nested listing record boundaries are ambiguous')
    records = [_record(item, config, url) for item in containers]
    for record in records:
        # Literal calendar callbacks do not grant another publisher or namespace acquisition rights.
        if 'literal_link' in config and not permitted_listing(source,record['url']):
            raise ValueError('Literal PDF URL is outside its publisher namespace')
        permitted = permitted_record_target(source, record['url'], record['record_type'])
        if not permitted:
            raise ValueError('Primary record URL is outside its publisher namespace')
    next_links = [urljoin(url, item.attrs['href']) for item in nodes if item.tag == 'a'
                  and 'next' in item.attrs.get('rel', '').split() and item.attrs.get('href')]
    pagination_terminal = False
    if 'pagination_scope' in config:
        def visible(node):
            if node.tag in IGNORED - {'nav'} or _hidden(node):
                return
            yield node
            for child in node.children:
                if isinstance(child, Element):
                    yield from visible(child)
        scopes = [item for item in visible(tree.root) if _matches(item, config['pagination_scope'])]
        if len(scopes) > 1:
            raise ValueError('Pagination scope is ambiguous')
        selected = ([item for item in visible(scopes[0]) if _matches(item, config['pagination_next'])]
                    if scopes else [])
        if any(item.tag != 'a' or not item.attrs.get('href') for item in selected):
            raise ValueError('Pagination continuation is not a link')
        if scopes and 'pagination_end' in config:
            ends = [item for item in visible(scopes[0]) if _matches(item, config['pagination_end'])]
            ended = [item for item in ends if any(child is link for child in visible(item) for link in selected)]
            if ended:
                if len(ended) != 1 or len(selected) != 1 or selected[0].attrs['href'] != '#':
                    raise ValueError('Pagination terminal evidence is ambiguous')
                pagination_terminal, selected = True, []
        next_links += [urljoin(url, item.attrs['href']) for item in selected]
    if len(set(next_links)) > 1 or any(not permitted_listing(source, link) for link in next_links):
        raise ValueError('Ambiguous or unauthorized listing continuation')
    terminal = config.get('self_link') is True or pagination_terminal
    if 'end' in config:
        from .banks import normalized
        markers = [item for item in nodes if _matches(item, config['end'])]
        if 'end_text' in config and any(normalized(_text(item)) != normalized(config['end_text']) for item in markers):
            raise ValueError('Listing terminal text changed')
        terminal |= bool(markers)
    empty = any(_matches(item, config['empty']) for item in nodes) if 'empty' in config else False
    if empty and records or terminal and next_links:
        raise ValueError('Listing terminal evidence contradicts its records or continuation')
    # Configured calendars can prove an empty month from their full grid in the transport step.
    # Until then, zero rows still carry unknown exhaustion rather than a verified-empty claim.
    if not records and not empty and 'month_calendar' not in source['config']:
        raise ValueError('Missing record boundary is not a verified empty listing')
    unique = {}
    for record in records:
        if record['record_key'] in unique and unique[record['record_key']] != record:
            raise ValueError('Publisher reused a record identity with conflicting contents')
        unique[record['record_key']] = record
    total = None
    if 'pagination_total' in config:
        from .banks import normalized
        totals = [item for item in nodes if _matches(item, config['pagination_total'])]
        if len(totals) != 1:
            raise ValueError('Pagination total missing or ambiguous')
        match = re.fullmatch(r'([0-9]{1,9})\s+(.+)', _text(totals[0]))
        if not match or normalized(match[2]) != normalized(config['pagination_total_label']):
            raise ValueError('Pagination total label changed')
        total = int(match[1])
    return list(unique.values()), {'count': len(records), 'next_url': next_links[0] if next_links else None, 'total': total,
                     'exhaustion': 'explicit_end' if terminal or empty else 'unknown',
                     'raw_rows': len(records), 'unresolved_rows': sum(item['record_type'] == 'unresolved' for item in records)}
