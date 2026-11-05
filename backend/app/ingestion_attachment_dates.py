"""Bind literal publication dates to one explicitly identified HTML attachment."""
from .ingestion_lifecycle import _instant


def publication_metadata(anchor, ancestors):
    """Read semantic publication metadata only inside one attachment's structural scope."""
    if not isinstance(anchor, dict) or anchor.get('tag') != 'a' or not isinstance(anchor.get('attributes'), dict) or not isinstance(ancestors, (tuple, list)):
        raise ValueError('Invalid attachment structure')
    scope = anchor
    for parent in reversed(ancestors):
        if parent['tag'] in ('li', 'tr', 'article'):
            scope = parent
            break
    nodes = list(_nodes(scope))
    links = [node for node in nodes if node['tag'] == 'a' and 'href' in node['attributes']]
    dates = [node for node in nodes if node['tag'] == 'time'
             and node['attributes'].get('itemprop') == 'datePublished']
    evidence = [{'attributes': node['attributes'], 'text': _text(node)} for node in dates[:8]]
    value = None
    if len(links) == 1 and links[0] is anchor and len(dates) == 1:
        literal = dates[0]['attributes'].get('datetime')
        if _valid_date(literal):
            value = literal
    return {'published_at': value, 'publication_evidence': {'scope_tag': scope['tag'],
        'link_literal': anchor['attributes']['href'], 'dates': evidence,
        'state': 'confirmed' if value is not None else 'unconfirmed'}}


def validate_publication_metadata(link):
    """Reject malformed CPU metadata before retaining external inspection results."""
    if not isinstance(link, dict) or not isinstance(link.get('literal'), str):
        raise ValueError('Invalid attachment metadata boundary')
    if 'publication_evidence' not in link:
        if link.get('published_at') is not None:
            raise ValueError('Attachment publication date has no structural evidence')
        return
    proof = link['publication_evidence']
    if (not isinstance(proof, dict) or proof.get('scope_tag') not in ('a', 'li', 'tr', 'article')
            or proof.get('link_literal') != link['literal'] or proof.get('state') not in ('confirmed', 'unconfirmed')
            or not isinstance(proof.get('dates'), list) or len(proof['dates']) > 8):
        raise ValueError('Invalid attachment publication evidence')
    for date in proof['dates']:
        if (not isinstance(date, dict) or not isinstance(date.get('attributes'), dict)
                or not isinstance(date.get('text'), str) or len(date['text']) > 2000):
            raise ValueError('Invalid attachment date literal')
    value = link.get('published_at')
    if proof['state'] == 'confirmed':
        if (not _valid_date(value) or len(proof['dates']) != 1
                or proof['dates'][0]['attributes'].get('itemprop') != 'datePublished'
                or proof['dates'][0]['attributes'].get('datetime') != value):
            raise ValueError('Attachment date disagrees with its literal evidence')
    elif value is not None:
        raise ValueError('Unconfirmed attachment date must remain unknown')


def _valid_date(value):
    if not isinstance(value, str) or not 10 <= len(value) <= 40:
        return False
    try:
        _instant(value)
    except ValueError:
        return False
    return True


def _nodes(node):
    if isinstance(node, str) or node['tag'] in ('nav', 'header', 'footer', 'aside'):
        return
    style = ''.join(node['attributes'].get('style', '').lower().split())
    if 'display:none' in style or 'visibility:hidden' in style:
        return
    yield node
    for child in node['children']:
        yield from _nodes(child)


def _text(node):
    return ''.join(child if isinstance(child, str) else _text(child) for child in node['children'])
