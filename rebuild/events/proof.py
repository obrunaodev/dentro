"""Data-configured event identity, official authority edges and reader evidence."""
from html.parser import HTMLParser
import http.client
from datetime import datetime
from io import BytesIO
import re
import time
import unicodedata
from urllib.parse import urljoin, urlsplit
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from rebuild.institutions.source import decode, MAX_RESPONSE
from rebuild.core.encoding import canonical, digest
from rebuild.core.urls import source_url
from rebuild.events.transport import fetch


class References(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.urls, self.anchors, self.text, self.hidden = [], [], [], 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag in ('a', 'script') and len(attributes) != len(attrs):
            raise ValueError('Ambiguous HTML attributes')
        if tag in ('script', 'style'):
            self.hidden += 1
        if tag == 'a' and attributes.get('href'):
            self.urls.append(attributes['href'])
            self.anchors.append(attributes['href'])
        if tag == 'script' and attributes.get('src'):
            self.urls.append(attributes['src'])

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)


def normalized(text):
    """Compare native text without layout whitespace or typographic ligatures."""
    if not isinstance(text, str):
        raise ValueError('Text required')
    return ' '.join(unicodedata.normalize('NFKC', text).split()).casefold()


def validate(policy):
    """Require a finite reviewed graph with independent identity assertions."""
    if not isinstance(policy, dict) or policy.get('version') != 1:
        raise ValueError('Event policy version required')
    if not isinstance(policy['route_key'], str) or not 1 <= len(policy['route_key']) <= 120:
        raise ValueError('Bounded event route key required')
    if policy['lifecycle'] != 'historical_closed' or policy['active_admission'] is not False:
        raise ValueError('This qualifier only admits historical consultation routes')
    documents = policy['documents']
    if not isinstance(documents, dict) or not 3 <= len(documents) <= 16:
        raise ValueError('Bounded official document graph required')
    urls = []
    for key, spec in documents.items():
        if not re.fullmatch('[a-z][a-z0-9_-]{0,40}', key):
            raise ValueError('Invalid source key')
        source_url(spec['url'])
        if spec['medium'] not in ('html', 'pdf', 'json', 'script'):
            raise ValueError('Unsupported native reader')
        if not isinstance(spec['required'], list) or any(not isinstance(s, str) or not 1 <= len(s) <= 1000 for s in spec['required']):
            raise ValueError('Bounded document assertions required')
        urls.append(spec['url'])
    if len(set(urls)) != len(urls):
        raise ValueError('Distinct official endpoints required')
    for identity in ('issuer', 'event_scope', 'act'):
        rule = policy['identity'][identity]
        minimum = 3 if identity in ('issuer', 'event_scope') else 2
        if not isinstance(rule['text'], str) or not rule['text'] or len(set(rule['documents'])) < minimum:
            raise ValueError('Independent three-source identity required')
        if any(key not in documents for key in rule['documents']):
            raise ValueError('Unknown identity source')
    for edge in policy['edges']:
        if edge['from'] not in documents or edge['to'] not in documents or edge['from'] == edge['to']:
            raise ValueError('Independent graph edge required')
        if edge['kind'] not in ('reference', 'text_url', 'recipe', 'json_file', 'identity'):
            raise ValueError('Unsupported provenance edge')
    reached = set(policy['authority_roots'])
    for _ in documents:
        reached |= {e['to'] for e in policy['edges'] if e['from'] in reached}
    if reached != set(documents):
        raise ValueError('Every endpoint must derive from official authority root')
    if not isinstance(policy['reader_limits'], dict) or not policy['reader_limits']['unqualified']:
        raise ValueError('Explicit reader gaps required')
    if 'javascript_attachment' in policy:
        from rebuild.events.script_attachment import validate_recipe
        validate_recipe(policy['javascript_attachment'], documents)


def native(raw, medium, pages=None):
    """Read bounded native source text without OCR, models or script execution."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_RESPONSE:
        raise ValueError('Bounded source bytes required')
    if medium == 'pdf':
        reader = PdfReader(BytesIO(raw), strict=True)
        if not 1 <= len(reader.pages) <= 160:
            raise ValueError('PDF page budget exceeded')
        selected = list(range(1, len(reader.pages) + 1)) if pages is None else pages
        if (not isinstance(selected, list) or not selected or len(set(selected)) != len(selected)
                or any(type(page) is not int or not 1 <= page <= len(reader.pages) for page in selected)):
            raise ValueError('Valid native PDF page selection required')
        return '\n'.join(reader.pages[page - 1].extract_text() for page in selected), []
    if medium == 'html':
        parser = References()
        parser.feed(raw.decode('utf-8'))
        parser.close()
        return ' '.join(parser.text), parser.urls
    if medium == 'json':
        return canonical(decode(raw)).decode(), []
    return raw.decode('utf-8'), []


def edge_proof(edge, policy, bodies, texts, references):
    """Verify cross-domain authorization separately from event correspondence."""
    source, target = edge['from'], edge['to']
    url = policy['documents'][target]['url']
    if edge['kind'] == 'identity':
        for name in edge['rules']:
            rule = policy['identity'][name]
            if (source not in rule['documents'] or target not in rule['documents']
                    or any(normalized(rule['text']) not in normalized(texts[key]) for key in (source, target))):
                raise ValueError('Independent scoped act correspondence missing')
    elif edge['kind'] == 'reference':
        if url not in {urljoin(policy['documents'][source]['url'], item) for item in references[source]}:
            raise ValueError('Official source does not link the exact endpoint')
    elif edge['kind'] == 'text_url':
        # Published HTTP references are upgraded to TLS only; no HTTP request is sent.
        cited = edge['cited_url']
        if cited.replace('http://', 'https://', 1) != url or normalized(cited) not in normalized(texts[source]):
            raise ValueError('Official native text lacks the event URL')
    elif edge['kind'] == 'recipe':
        text = bodies[source].decode('utf-8')
        if not edge['literals'] or any(item not in text for item in edge['literals']):
            raise ValueError('Supported public API recipe absent')
        slug = urlsplit(policy['documents'][edge['event_source']]['url']).path.rstrip('/').split('/')[-1]
        if edge['template'].replace('{event}', slug) != url:
            raise ValueError('API endpoint differs from official event route')
    else:
        document = decode(bodies[source])
        if document[edge['event_field']].casefold() != edge['event_value'].casefold():
            raise ValueError('Wrong banca API event')
        entries = document[edge['files_field']]
        if not isinstance(entries, list) or len(entries) > 500:
            raise ValueError('Bounded attachment listing required')
        candidates = [entry for entry in entries if entry[edge['filename_field']] == edge['filename']]
        script = bodies[edge['base_source']].decode('utf-8')
        derived = edge['base'] + (edge['path_template'].replace('{type}', document[edge['type_field']])
                  .replace('{event}', document[edge['event_field']].lower()).replace('{filename}', edge['filename']))
        if (edge['base_literal'] not in script or edge['base'] not in edge['base_literal']
                or any(item not in script for item in edge['literals'])
                or len(candidates) != 1 or candidates[0][edge['guid_field']] is not False or derived != url):
            raise ValueError('Official event does not list exact attachment')
    return dict(edge, cross_domain=urlsplit(policy['documents'][source]['url']).hostname != urlsplit(url).hostname)


def assess(policy, captures, failures=None):
    """Revalidate retained raw bytes and produce qualified or explicit unresolved gaps."""
    validate(policy)
    if not isinstance(captures, dict) or not set(captures) <= set(policy['documents']):
        raise ValueError('Known captures required')
    gaps, texts, references, bodies, observations = list(failures or []), {}, {}, {}, {}
    if sum(len(record['raw']) for record in captures.values()) > 24 * 1024 * 1024:
        raise ValueError('Retained event capture budget exceeded')
    for key, spec in policy['documents'].items():
        if key not in captures:
            gaps.append({'source': key, 'reason': 'source_unavailable'})
            continue
        record = captures[key]
        if record['requested_url'] != spec['url'] or record['url'] not in spec.get('redirects', []) + [spec['url']]:
            raise ValueError('Source origin differs from reviewed endpoint')
        raw = record['raw']
        if digest(raw) != record['sha256']:
            raise ValueError('Capture digest mismatch')
        expected = {'html': 'text/html', 'pdf': 'application/pdf', 'json': 'application/json'}
        if spec['medium'] in expected and record['content_type'] != expected[spec['medium']]:
            raise ValueError('Source medium differs from reviewed reader')
        hops = record['hops']
        if (not isinstance(hops, list) or not 1 <= len(hops) <= 4 or hops[0]['url'] != record['requested_url']
                or hops[-1] != {'url': record['url'], 'status': 200}
                or any(hop['status'] not in (301, 302, 303, 307, 308) for hop in hops[:-1])
                or len({hop['url'] for hop in hops}) != len(hops)
                or datetime.fromisoformat(record['retrieved_at']).tzinfo is None):
            raise ValueError('Complete timestamped transport receipt required')
        for hop in record['hops']:
            source_url(hop['url'])
            if hop['url'] not in spec.get('redirects', []) + [spec['url']]:
                raise ValueError('Untrusted redirect receipt')
        bodies[key], observations[key] = raw, {k: v for k, v in record.items() if k != 'raw'}
        try:
            texts[key], references[key] = native(raw, spec['medium'], spec.get('pages'))
            if spec.get('json_equals'):
                document = decode(raw)
                if any(document[field] != value for field, value in spec['json_equals'].items()):
                    raise ValueError('Official event fields differ')
            if any(normalized(s) not in normalized(texts[key]) for s in spec['required']):
                raise ValueError('Document assertions differ')
            if 'scope' in spec:
                start, end = spec['scope']['start'], spec['scope']['end']
                text = normalized(texts[key])
                if text.count(normalized(start)) != 1:
                    raise ValueError('Unique act scope start required')
                beginning = text.index(normalized(start))
                ending = text.find(normalized(end), beginning)
                if ending < beginning:
                    raise ValueError('Act scope end missing')
                texts[key] = text[beginning:ending + len(normalized(end))]
        except (ValueError, UnicodeError, KeyError, PyPdfError) as error:
            gaps.append({'source': key, 'reason': str(error)})
    for name, rule in policy['identity'].items():
        for key in rule['documents']:
            if key not in texts or normalized(rule['text']) not in normalized(texts[key]):
                gaps.append({'source': key, 'reason': 'identity_mismatch:' + name})
    edges = []
    for edge in policy['edges']:
        try:
            edges.append(edge_proof(edge, policy, bodies, texts, references))
        except (ValueError, KeyError, TypeError, UnicodeError) as error:
            gaps.append({'source': edge['from'], 'target': edge['to'], 'reason': str(error)})
    javascript = {}
    if 'javascript_attachment' in policy:
        from rebuild.events.script_attachment import qualify
        try:
            javascript = {'javascript_attachment': qualify(policy, captures, texts)}
        except (ValueError, KeyError, TypeError, UnicodeError) as error:
            gaps.append({'source': policy['javascript_attachment']['page'], 'reason': str(error)})
    return {'state': 'qualified' if not gaps else 'unresolved', 'gaps': gaps,
            'observations': observations, 'edges': edges, 'active_admission': False,
            'lifecycle': policy['lifecycle'], 'reader_limits': policy['reader_limits'],
            'qualification_kind': 'javascript_attachment' if 'javascript_attachment' in policy else 'event_specific_route',
            'act_correspondence': policy['act_correspondence'], **javascript}


def acquire(policy, *, fetcher=fetch, seconds=150):
    """Capture the finite reviewed graph and retain failures as qualification gaps."""
    validate(policy)
    if type(seconds) is not int or not 1 <= seconds <= 150 or not callable(fetcher):
        raise ValueError('Finite event acquisition budget required')
    deadline, captures, failures, total = time.monotonic() + seconds, {}, [], 0
    for key, spec in policy['documents'].items():
        try:
            record = fetcher(spec['url'], [spec['url']] + spec.get('redirects', []), deadline)
            total += len(record['raw'])
            if total > 24 * 1024 * 1024 or time.monotonic() > deadline:
                raise ValueError('Event acquisition budget exceeded')
            captures[key] = record
        except (OSError, ValueError, http.client.HTTPException) as error:
            failures.append({'source': key, 'reason': type(error).__name__})
    return captures, failures
