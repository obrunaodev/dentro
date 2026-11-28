"""Verify explicit firstparty listing links and parse replacement source bytes."""
import base64
from datetime import date
from html.parser import HTMLParser
import time
from urllib.parse import urljoin
from rebuild.institutions.source import fetch
from rebuild.core.encoding import digest
from rebuild.core.urls import source_url
from rebuild.listings.protocol import DOM, publication_date, validate_inputs, parse


class Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.current = [], None

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            if self.current is not None:
                raise ValueError('Nested authority links rejected')
            attributes = dict(attrs)
            if len(attributes) != len(attrs):
                raise ValueError('Duplicate authority link attributes')
            self.current = [attributes.get('href'), '']

    def handle_data(self, data):
        if self.current is not None:
            self.current[1] += data

    def handle_endtag(self, tag):
        if tag == 'a' and self.current is not None:
            self.links.append(self.current)
            self.current = None


def validate_policy(policy):
    """Require an explicit trusted firstparty scope and effective interval."""
    fields = {'authority_url', 'link_text', 'scope', 'effective_from', 'effective_until', 'adapter'}
    if not isinstance(policy, dict) or set(policy) != fields:
        raise ValueError('Exact authority policy fields required')
    source_url(policy['authority_url'])
    for key in ('scope', 'link_text'):
        if not isinstance(policy[key], str) or not 1 <= len(policy[key]) <= 500:
            raise ValueError('Explicit authority scope and link text required')
    if policy['scope'] not in policy['link_text']:
        raise ValueError('Authority link must explicitly name the effective scope')
    if policy['adapter'] not in ('fixture-v1', 'dom-date-v1', 'date-json-v1', 'handoff-v1', 'qualified-direct-pdf-v1'):
        raise ValueError('Unsupported replacement reader')
    lower = date.fromisoformat(policy['effective_from'])
    upper = date.fromisoformat(policy['effective_until'])
    if lower.isoformat() != policy['effective_from'] or upper.isoformat() != policy['effective_until'] or lower > upper:
        raise ValueError('Canonical effective interval required')


def capture(url, deadline):
    """Read exact guarded public HTTPS bytes and verify the transport receipt."""
    receipt = fetch({'key': 'listing-route', 'url': url}, deadline)
    raw = base64.b64decode(receipt['raw_base64'], validate=True)
    if receipt['url'] != url or digest(raw) != receipt['sha256']:
        raise ValueError('Route transport receipt mismatch')
    return raw


def _verify_handoff_root(inputs, url, raw, fetcher):
    from rebuild.blind.handoff import DEFAULT_LIMITS, _initial_state, _expand_html
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 3 * 1024 * 1024:
        raise ValueError('Bounded handoff root body required')
    configuration = inputs['handoff']
    state = _initial_state(configuration['notice'], configuration['policy'], tuple(configuration['window']),
                           DEFAULT_LIMITS, fetcher, False)
    tasks = [task for task in state['queue'] if task['url'] == url]
    if not tasks:
        raise ValueError('Replacement root lacks notice-derived source authority')
    _expand_html({'url': url, 'sha256': digest(raw), 'raw': raw}, tasks[0], state)
    if not any(edge['kind'] in ('event', 'navigation', 'document') for edge in state['edges']):
        raise ValueError('Replacement has no supported static handoff rows')


def verify(policy, inputs, day, *, fetcher=capture, seconds=60):
    """Re-fetch independent authority and every candidate page before activation."""
    validate_policy(policy)
    validate_inputs(inputs)
    if (not isinstance(day, str) or date.fromisoformat(day).isoformat() != day
            or not policy['effective_from'] <= day <= policy['effective_until']):
        raise ValueError('Replacement outside authority effective interval')
    if inputs['adapter'] != policy['adapter']:
        raise ValueError('Replacement reader differs from authority policy')
    if inputs['adapter'] == 'handoff-v1' and not (
            policy['effective_from'] <= inputs['handoff']['window'][0] <= inputs['handoff']['window'][1] <= policy['effective_until']):
        raise ValueError('Handoff observation outside authority effective scope')
    if type(seconds) is not int or not 1 <= seconds <= 150 or not callable(fetcher):
        raise ValueError('Bounded route verification required')
    deadline = time.monotonic() + seconds
    authority = fetcher(policy['authority_url'], deadline)
    if not isinstance(authority, bytes) or not 0 < len(authority) <= 3 * 1024 * 1024:
        raise ValueError('Bounded authority body required')
    parser = Links()
    parser.feed(authority.decode('utf-8'))
    parser.close()
    if parser.current is not None:
        raise ValueError('Unclosed authority link')
    links = {urljoin(policy['authority_url'], href) for href, text in parser.links
             if href and ' '.join(text.split()) == policy['link_text']}
    pages = []
    total = len(authority)
    for number, url in enumerate(inputs['pages']):
        if inputs['adapter'] in ('dom-date-v1', 'date-json-v1'):
            published = url[len(DOM):] if inputs['adapter'] == 'dom-date-v1' else publication_date(inputs, url)
            if not policy['effective_from'] <= published <= policy['effective_until']:
                raise ValueError('Candidate archive date outside authority effective scope')
        if url == policy['authority_url'] or url not in links:
            raise ValueError('Independent explicit scoped firstparty link required')
        raw = fetcher(url, deadline)
        if inputs['adapter'] == 'handoff-v1':
            _verify_handoff_root(inputs, url, raw, fetcher)
        else:
            parse(raw, inputs, number)
        total += len(raw)
        if total > 24 * 1024 * 1024:
            raise ValueError('Route evidence exceeds capture limit')
        pages.append({'url': url, 'sha256': digest(raw), 'raw': raw.hex()})
    if time.monotonic() > deadline:
        raise TimeoutError('Route verification deadline exceeded')
    return {'day': day, 'authority_sha256': digest(authority), 'authority_raw': authority.hex(), 'pages': pages}
