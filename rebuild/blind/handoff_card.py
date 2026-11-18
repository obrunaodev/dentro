"""Associate a generic event link with a distinct heading inside one static card."""
from collections import Counter, defaultdict
import re

from rebuild.blind.handoff_html import normalized


CTA = {'saiba mais', 'veja mais', 'ver detalhes'}
HEADING_TAGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
CARD_TAGS = {'article', 'li'}
BOUNDARY_TAGS = CARD_TAGS | {'aside', 'footer', 'nav', 'section', 'template'}
CONTEST_HEADING = re.compile(r'^(?:concurso publico|processo seletivo|edital)\b')
PUBLISHED = re.compile(r'publicado em:\s*\d{2}/\d{2}\s*/\s*(?:\d{2}|\d{4})')


def _text(node):
    return ' '.join(' '.join(node['text']).split())


def _members(card, children):
    members, pending = [], [(node, node) for node in children[id(card)]]
    while pending:
        if len(members) + len(pending) > 48:
            return None
        node, branch = pending.pop()
        attrs = node['attrs']
        if (node['tag'] in BOUNDARY_TAGS or attrs.get('role') in ('article', 'listitem')
                or 'card' in (attrs.get('class') or '').split() or 'hidden' in attrs or attrs.get('aria-hidden') == 'true'):
            return None
        members.append((node, branch))
        pending.extend((child, branch) for child in children.get(id(node), ()))
    return members


def _heading(link, children):
    if any('hidden' in node['attrs'] or node['attrs'].get('aria-hidden') == 'true' for node in link['parents']):
        return None
    for card in reversed(link['parents'][-4:]):
        if card['tag'] not in CARD_TAGS | {'div'}:
            continue
        members = _members(card, children)
        if members is None:
            return None
        links = [(node, branch) for node, branch in members if node['tag'] == 'a']
        if len(links) != 1:
            return None
        headings = [(_text(node), branch) for node, branch in members if node['tag'] in HEADING_TAGS
                    or node['tag'] == 'p' and CONTEST_HEADING.match(normalized(_text(node)))]
        if not headings and card['tag'] == 'div':
            continue
        if len(headings) != 1 or headings[0][1] is links[0][1]:
            return None
        title, title_branch = headings[0]
        if card['tag'] == 'div':
            # An unmarked div needs an independent publication slot to establish its card boundary.
            remaining = [node for node in children[id(card)] if node is not title_branch and node is not links[0][1]]
            if len(remaining) != 1 or not PUBLISHED.fullmatch(normalized(_text(remaining[0]))):
                return None
        return title if len(title) <= 240 else None
    return None


def card_headings(parser):
    """Yield bounded one-link card candidates without changing original link or row text."""
    if len(parser.links) > 1000:
        return
    children = defaultdict(list)
    for node in parser.nodes:
        if node['parents']:
            children[id(node['parents'][-1])].append(node)
    hrefs = Counter(link['attrs']['href'] for link in parser.links)
    for link in parser.links:
        href = link['attrs']['href']
        if hrefs[href] == 1 and 'onclick' not in link['attrs'] and normalized(_text(link)) in CTA:
            title = _heading(link, children)
            if title is not None:
                yield href, title
