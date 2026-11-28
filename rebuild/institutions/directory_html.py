"""Read bounded, reviewed listing structures; never crawl linked institution sites."""
from html.parser import HTMLParser
import re
from urllib.parse import urljoin

from rebuild.institutions.normalize import VOID, label
from rebuild.core.encoding import digest
from rebuild.core.urls import source_url


class ListingError(ValueError):
    """A fetched document could not establish the reviewed listing boundary."""


def require(condition, reason):
    if not condition:
        raise ListingError(reason)


class Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent = tag, {k: v if v is not None else '' for k,v in attrs}, parent
        self.valid = len(self.attrs) == len(attrs)
        self.children = []

    def nodes(self, tag=None, css=None):
        for child in self.children:
            if isinstance(child, Node):
                if (tag is None or child.tag == tag) and (css is None or css in child.attrs.get('class', '').split()):
                    yield child
                yield from child.nodes(tag, css)

    def text(self):
        return ' '.join(' '.join(item.text() if isinstance(item, Node) else item for item in self.children).split())


def one(items):
    items = list(items)
    require(len(items) == 1, 'Required source element absent or ambiguous')
    return items[0]


class Tree(HTMLParser):
    """Retain hierarchy so navigation anchors cannot serve as directory rows."""

    def __init__(self, text):
        super().__init__()
        self.root = Node('', [], None)
        self.stack, self.count = [self.root], 0
        self.feed(text)
        self.close()
        for unclosed in self.stack[1:]:
            unclosed.valid = False
        html = one(self.root.nodes('html'))
        body = one(html.nodes('body'))
        require(elements(self.root) == [html] and body.parent is html and html.valid and body.valid,
                'Incomplete or ambiguous HTML envelope')

    def handle_starttag(self, tag, attrs):
        self.count += 1
        require(len(self.stack) < 80 and self.count <= 50000, 'Directory HTML complexity limit exceeded')
        node = Node(tag, attrs, self.stack[-1])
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
                for unclosed in self.stack[index+1:]:
                    unclosed.valid = False
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def grouped_rows(root, policy):
    content = one(root.nodes('div', 'view-content'))
    for group in elements(content):
        require(group.tag == 'div' and 'views-row' in group.attrs.get('class', '').split(), 'Unexpected group container')
        children = elements(group)
        require(len(children) >= 2, 'Directory group has no heading or rows')
        heading, *rows = children
        require(heading.tag == 'h3' and 'js-views-accordion-group-header' in heading.attrs.get('class', '').split(),
                'Group heading not recognized')
        members = []
        for row in rows:
            require(row.tag == 'div' and 'views-row' in row.attrs.get('class', '').split(), 'Unexpected group row')
            cell = one(row.nodes('div', 'title-estrutura-governamental'))
            anchor = one(cell.nodes('a'))
            members.append((anchor, anchor.text()))
        require(group.text() == ' '.join([heading.text(), *(name for _,name in members)]), 'Unaccounted text in directory group')
        yield heading.text(), members, []


def linked_panels(root, policy):
    container = one(root.nodes('div', 'panel-group'))
    for group in elements(container):
        require('panel' in group.attrs.get('class', '').split(), 'Unexpected panel container')
        heading = one(one(group.nodes('h4', 'panel-title')).nodes('a'))
        panel = one(node for node in group.nodes('div') if node.attrs.get('role') == 'tabpanel')
        require(heading.attrs.get('href') == '#' + panel.attrs.get('id', ''), 'Broken panel heading relationship')
        members = []
        for row in elements(one(panel.nodes('ul'))):
            require(row.tag == 'li' and 'view-list-item' in row.attrs.get('class', '').split(), 'Unexpected panel row')
            anchor = one(one(row.nodes('span', 'item_eg')).nodes('a'))
            members.append((anchor, anchor.text()))
        section = one(panel.nodes('ul'))
        require(section.text() == ' '.join(name for _,name in members), 'Unaccounted text in panel list')
        yield heading.text(), members, [heading]


def labelled_examples(root, policy):
    wrapper = root.parent
    siblings = elements(wrapper.parent)
    index = siblings.index(wrapper)
    require(index > 0 and siblings[index-1].tag == 'h3' and siblings[index-1].text() == policy['section_title'],
            'Examples are outside the reviewed source section')
    members = []
    for item in elements(one(root.nodes('ul'))):
        require(item.tag == 'li', 'Unexpected example row')
        name = one(item.nodes('strong')).text()
        require(name.endswith(':'), 'Expected a labelled institutional example')
        anchor = one(item.nodes('a'))
        require(item.text() == name + ' ' + anchor.text(), 'Unexpected text in domain example')
        members.append((anchor, name[:-1]))
    yield policy['section_title'], members, []


def _named_tables(root, policy):
    """Read a roster with one named portal link per row and a pinned directory introduction."""
    parts = elements(root)
    require(bool(parts) and parts[0].tag=='p','Directory introduction is missing')
    intro,*rows = parts
    control = one(intro.nodes('a'))
    require(control.attrs.get('href')==policy['intro_url'],'Unexpected directory introduction link')
    if rows and rows[-1].tag=='div' and not elements(rows[-1]) and not rows[-1].text():
        rows = rows[:-1]
    members = []
    for row in rows:
        table = one(elements(row))
        require(row.tag=='div' and table.tag=='table','Unexpected institution row')
        heading = one(table.nodes('h3'))
        anchor = one(elements(heading))
        require(anchor.tag=='a' and anchor.text()==row.text(),'Unexpected institution row text')
        members.append((anchor,anchor.text()))
    yield policy['section_title'], members, [control]


def elements(node):
    return [child for child in node.children if isinstance(child, Node)]


def identity(provider, native):
    """Match the C1.2 provider/native identifier algorithm, without cross-provider guesses."""
    return 'institution:' + digest((label(provider) + '\0' + label(native)).encode())


def member(policy, group, anchor, name):
    href = anchor.attrs.get('href')
    require(isinstance(href, str) and href and not href.startswith(('#', '?'))
            and '\\' not in href and not any(c.isspace() or ord(c) < 32 for c in href), 'Invalid directory row link')
    # Linked HTTP identities are opaque native values, never HTTP acquisition targets.
    try:
        native = urljoin(policy['url'], href)
        if 'member_url_pattern' in policy:
            require(re.fullmatch(policy['member_url_pattern'], native), 'Directory record URI outside reviewed row structure')
        parsed = source_url(native.replace('http://', 'https://', 1))
        require(not re.fullmatch('[0-9.]+', parsed.hostname), 'Invalid native URI host')
        name, native = label(name), label(native)
    except ValueError as error:
        raise ListingError('Invalid native directory identity or name') from error
    families = set(policy['groups'][group])
    for section, pattern, family in policy['name_rules']:
        if section in ('*', group) and re.match(pattern, name, re.IGNORECASE):
            families.add(family)
    return {'institution_id': identity(policy['provider'], native), 'native_id': native, 'name': name,
            'source_group': group, 'families': sorted(families or {'unclassified'})}


from rebuild.institutions.directory_roster import regional_courts


LAYOUTS = {'regional_courts': regional_courts, 'grouped_rows': grouped_rows, 'linked_panels': linked_panels,
           'labelled_examples': labelled_examples, 'named_tables': _named_tables}


def enumerate_listing(text, policy):
    """Read every row in a bounded source block, rejecting ambiguous or partial layouts."""
    if not isinstance(text, str) or not isinstance(policy, dict):
        raise ValueError('Source page and reviewed policy required')
    tree = Tree(text).root
    require(one(tree.nodes('title')).text() == policy['title'], 'Different source page title')
    body = one(tree.nodes('body'))
    key, value = next(iter(policy['root'].items()))
    root = one(n for n in body.nodes() if (value in n.attrs.get('class', '').split()
               if key == 'class' else n.attrs.get(key) == value))
    ancestor = root
    while ancestor is not None:
        require(ancestor.tag not in ('nav','header','footer','aside','template','noscript')
                and ancestor.attrs.get('role') not in ('navigation','menu','menuitem')
                and 'hidden' not in ancestor.attrs and ancestor.attrs.get('aria-hidden','').lower() != 'true',
                'Directory marker belongs to hidden content or navigation')
        ancestor = ancestor.parent
    require(all(n.valid for n in [root, *root.nodes()]), 'Malformed directory evidence subtree')
    require(not any(n.tag in ('script','iframe','form','nav','template','noscript') or 'pager' in n.attrs.get('class', '').lower()
                    for n in root.nodes()), 'Interactive or paginated directory is unresolved')
    require(not any('next' in n.attrs.get('rel', '').lower().split() for n in tree.nodes()),
            'Paginated source is unresolved')
    recognized, groups, records = set(), set(), {}
    for group, entries, controls in LAYOUTS[policy['layout']](root, policy):
        require(group in policy['groups'] and group not in groups and entries, 'Missing, duplicate, empty or unknown listing group')
        groups.add(group)
        recognized.update(controls)
        for anchor, name in entries:
            row = member(policy, group, anchor, name)
            require(row['institution_id'] not in records, 'Duplicate native identity inside scope')
            recognized.add(anchor)
            records[row['institution_id']] = row
    require(groups == policy['groups'].keys() and recognized == set(root.nodes('a')), 'Incomplete directory group or link accounting')
    require(0 < len(records) <= 2000, 'Invalid number of directory records')
    return [records[key] for key in sorted(records)]
