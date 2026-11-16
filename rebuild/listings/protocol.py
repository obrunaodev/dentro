"""Bounded listing adapters parse complete source bodies before checkpointing."""
from datetime import date
import base64
from rebuild.institutions.source import canonical, decode, digest, fetch, source_url

DOM = 'https://api-dom.pbh.gov.br/api/v1/edicoes/buscarpublicacaopordata?data='


def validate_inputs(inputs):
    """Validate immutable scan inputs, including an explicit adapter revision."""
    if not isinstance(inputs, dict) or set(inputs) != {'adapter', 'revision', 'pages'}:
        raise ValueError('Exact listing input fields required')
    if inputs['adapter'] not in ('fixture-v1', 'dom-date-v1') or type(inputs['revision']) is not int or inputs['revision'] < 1:
        raise ValueError('Unsupported listing adapter revision')
    pages = inputs['pages']
    if not isinstance(pages, list) or not 1 <= len(pages) <= 366:
        raise ValueError('Bounded explicit page sequence required')
    for url in pages:
        source_url(url)
        if inputs['adapter'] == 'dom-date-v1':
            if not url.startswith(DOM) or url != DOM + date.fromisoformat(url[len(DOM):]).isoformat():
                raise ValueError('Unreviewed DOM listing route')
    if len(set(pages)) != len(pages):
        raise ValueError('Repeated input page')


def parse(raw, inputs, page):
    """Parse every item or reject the entire page; never trust cached accepted JSON."""
    validate_inputs(inputs)
    if type(page) is not int or not 0 <= page < len(inputs['pages']):
        raise ValueError('Invalid listing page')
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 3 * 1024 * 1024:
        raise ValueError('Bounded source body required')
    value = decode(raw)
    if inputs['adapter'] == 'fixture-v1':
        if not isinstance(value, dict) or set(value) != {'items', 'complete', 'terminal'}:
            raise ValueError('Invalid fixture listing envelope')
        if value['complete'] is not True or type(value['terminal']) is not bool:
            raise ValueError('Partial listing page')
        items, terminal = value['items'], value['terminal']
    else:
        if not isinstance(value, dict) or value.get('success') is not True:
            raise ValueError('DOM listing unresolved')
        items = value.get('data')
        terminal = page == len(inputs['pages']) - 1
    if not isinstance(items, list) or len(items) > 10000:
        raise ValueError('Invalid bounded listing items')
    result = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('Invalid listing item')
        if inputs['adapter'] == 'dom-date-v1':
            native = item.get('id')
            if type(native) is not int or native <= 0 or item.get('dt_publicacao') != inputs['pages'][page][len(DOM):]:
                raise ValueError('DOM edition identity or publication date missing')
            identity = str(native)
        else:
            identity = item.get('id')
            if not isinstance(identity, str) or not 1 <= len(identity) <= 240:
                raise ValueError('Invalid fixture item identity')
        result.append((identity, item))
    if len({identity for identity, _ in result}) != len(result):
        raise ValueError('Duplicate item identity within listing page')
    # DOM empty dates are valid bounded pages, including weekends; they are not EOF.
    if not result and not terminal and inputs['adapter'] == 'fixture-v1':
        raise ValueError('Empty fixture page lacks explicit terminal evidence')
    if inputs['adapter'] == 'fixture-v1' and terminal != (page == len(inputs['pages']) - 1):
        raise ValueError('Terminal marker conflicts with explicit input bounds')
    return result, terminal


def fetch_page(inputs, page, deadline):
    """Use the existing public HTTPS boundary, with no redirects or private hosts."""
    validate_inputs(inputs)
    if type(page) is not int or not 0 <= page < len(inputs['pages']):
        raise ValueError('Invalid listing page')
    receipt = fetch({'key': 'listing', 'url': inputs['pages'][page]}, deadline)
    raw = base64.b64decode(receipt['raw_base64'], validate=True)
    if digest(raw) != receipt['sha256']:
        raise ValueError('Source transport digest mismatch')
    return raw
