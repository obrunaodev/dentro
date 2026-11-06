"""Enumerate official institutional directories using database-owned reader definitions."""
import hashlib
import json
import re
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from collectors.banks import label_matches, normalized
from collectors.sources import fetch, archive_response
from .discovery_provider import public_https
from .job_queue import verify_lease
from .source_registry import SourceRegistry

INVENTORY_VERSION = 5


def validate_detail_reader(reader):
    """Validate a scoped directory-detail reader before it can establish website evidence."""
    keys = {'scope_tag', 'scope_class', 'identity_tag', 'website_label'}
    if (not isinstance(reader, dict) or set(reader) != keys
            or reader['scope_tag'] not in ('article', 'section', 'div', 'main')
            or reader['identity_tag'] not in ('h1', 'h2', 'h3')
            or not isinstance(reader['scope_class'], str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', reader['scope_class'])
            or not isinstance(reader['website_label'], str)
            or not 1 <= len(reader['website_label'].strip()) <= 160):
        raise ValueError('Invalid official directory detail reader')
    return reader


def _identity(value):
    return ' '.join(normalized(value).split())


class DirectoryDetail(HTMLParser):
    def __init__(self, reader):
        super().__init__(convert_charrefs=True)
        self.reader, self.depth, self.scopes, self.excluded = reader, 0, 0, 0
        self.identity, self.anchor, self.parts = None, None, []
        self.identities, self.links = [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('nav', 'footer', 'aside', 'script', 'style'):
            self.excluded += 1
        if self.excluded:
            return
        if tag == self.reader['scope_tag']:
            if self.depth:
                self.depth += 1
            elif self.reader['scope_class'] in (attrs.get('class') or '').split():
                self.depth, self.scopes = 1, self.scopes + 1
        if not self.depth:
            return
        if tag == self.reader['identity_tag']:
            self.identity, self.parts = tag, []
        elif tag == 'a' and self.identity is None:
            self.anchor, self.parts = attrs.get('href'), []

    def handle_data(self, data):
        if self.depth and not self.excluded and (self.identity is not None or self.anchor is not None):
            self.parts.append(data)

    def handle_endtag(self, tag):
        if self.excluded:
            if tag in ('nav', 'footer', 'aside', 'script', 'style'):
                self.excluded -= 1
            return
        if not self.depth:
            return
        if tag == self.identity:
            self.identities.append(' '.join(''.join(self.parts).split()))
            self.identity, self.parts = None, []
        elif tag == 'a' and self.anchor is not None:
            self.links.append((self.anchor, ' '.join(''.join(self.parts).split())))
            self.anchor, self.parts = None, []
        if tag == self.reader['scope_tag']:
            self.depth -= 1


class DirectoryLinks(HTMLParser):
    def __init__(self, definition):
        super().__init__(convert_charrefs=True)
        self.definition, self.depth, self.tail = definition, 0, ''
        self.branch = definition.get('branch')
        self.anchor, self.label, self.entries = None, [], []

    def handle_starttag(self, tag, attrs):
        if tag == self.definition['entry_tag']:
            self.depth += 1
        if self.depth and tag == 'a':
            self.anchor, self.label = dict(attrs).get('href'), []

    def handle_data(self, text):
        self.tail = (self.tail + ' ' + normalized(text))[-250:]
        for branch, marker in self.definition.get('branch_markers', {}).items():
            if marker in self.tail:
                self.branch, self.tail = branch, ''
        if self.anchor is not None:
            self.label.append(text)

    def handle_endtag(self, tag):
        if tag == 'a' and self.anchor is not None:
            self.entries.append((self.anchor, ' '.join(''.join(self.label).split()), self.branch))
            self.anchor = None
        if tag == self.definition['entry_tag'] and self.depth:
            self.depth -= 1


def directory_entries(body, definition):
    """Read evidenced website links, excluding non-institution directory rows."""
    if not isinstance(body, bytes) or not isinstance(definition, dict):
        raise ValueError('Invalid official directory response')
    parser = DirectoryLinks(definition)
    parser.feed(body.decode('utf-8', errors='replace'))
    found = {}
    for href, label, branch in parser.entries:
        if (branch is None or not label or label_matches(definition['exclude_labels'], label)
                or 'include_labels' in definition and not label_matches(definition['include_labels'], label)):
            continue
        url = public_https(urljoin(definition['url'], href))
        if url is None:
            continue
        for name, pattern in definition.get('label_branches', {}).items():
            if label_matches(pattern, label):
                branch = name
        found[(url, branch)] = {'url': url, 'label': label, 'branch': branch}
    return list(found.values())


def discover_directory(repo, target, policy, lease, previous=None):
    """Persist institution targets and source candidates without assuming national completeness."""
    definition = next(item for item in policy['official_directories'] if item['id'] == target['directory_id'])
    body = fetch(definition['url'], timeout=policy['request_timeout_seconds'])
    digest = hashlib.sha256(body).hexdigest()
    archive = archive_response('institution_directories', body, digest)
    entries = directory_entries(body, definition)
    if not entries:
        raise ValueError('Official directory returned no recognized institution entries')
    previous = {} if (previous is None or previous.get('complete_scan')
                      or previous.get('inventory_version') != INVENTORY_VERSION) else previous
    processed = set(previous.get('processed_detail_urls', []))
    attempts = dict(previous.get('detail_attempts', {}))
    entries.sort(key=lambda item: attempts.get(item['url'], 0))
    municipalities = _municipality_index(repo, definition)
    registry, identifiers, errors, requests = SourceRegistry(repo), list(previous.get('candidate_ids', [])), [], 0
    for item in entries:
        if definition.get('detail_pages'):
            if item['url'] in processed:
                continue
            detail_url = item['url']
            # External links already name the institution's site; only directory-hosted
            # detail pages need a second lookup before creating an unapproved candidate.
            if urlsplit(detail_url).hostname == urlsplit(definition['url']).hostname:
                if requests >= policy['max_pages']:
                    continue
                requests += 1
                attempts[detail_url] = attempts.get(detail_url, 0) + 1
                try:
                    item = _directory_website(item, definition, policy)
                except (OSError, ValueError) as exc:
                    errors.append({'url': detail_url, 'error': type(exc).__name__, 'message': str(exc)[:300]})
                    continue
            processed.add(detail_url)
        scoped = _municipal_scope(municipalities, item, definition)
        if scoped is None:
            errors.append({'url': item['url'], 'label': item['label'], 'error': 'MunicipalityIdentityUnresolved'})
            continue
        identity = _store_institution(repo, registry, item, scoped, archive, digest, lease)
        identifiers.append(identity)
    pending = [item['url'] for item in entries if definition.get('detail_pages') and item['url'] not in processed]
    return {'inventory_version': INVENTORY_VERSION, 'directory_url': definition['url'], 'archive_key': archive, 'sha256': digest,
            'institutions_observed': len(entries), 'candidate_ids': list(dict.fromkeys(identifiers)),
            'processed_detail_urls': sorted(processed), 'pending_detail_urls': pending,
            'detail_attempts': attempts,
            'complete_scan': not pending, 'errors': errors,
            'complete': False, 'meaning': 'Institutions linked by this directory; not an exhaustive national inventory.'}


def _store_institution(repo, registry, item, definition, archive, digest, lease):
    geo = {'jurisdiction': definition['jurisdiction'], 'state': definition.get('state'),
           'municipality_id': definition.get('municipality_id')}
    identity = hashlib.sha256(json.dumps([item['url'], item['branch'], geo], sort_keys=True).encode()).hexdigest()[:24]
    candidate = {**item, 'id': identity, 'kind': 'institution', 'jurisdiction': definition['jurisdiction'],
        'geography': geo, 'provenance_url': item['directory_detail']['url'] if 'directory_detail' in item else definition['url'], 'status': 'discovered',
        'authority_status': 'pending', 'definition': None, 'collection_status': 'unvalidated',
        'discovery_evidence': {**({'directory_detail': item['directory_detail']} if 'directory_detail' in item else {}), 'official_directory': {'url': definition['url'], 'archive_key': archive, 'sha256': digest}}}
    registry.discover(candidate, lease=lease)
    identity = registry.identity_for(candidate)
    payload = {'kind': 'institution', **geo, 'branch': item['branch'], 'label': item['label'],
               'initial_urls': [item['url']], 'directory_provenance': definition['url']}
    with repo.connection() as db:
        verify_lease(db, lease)
        db.execute('''INSERT INTO discovery_targets(id,payload,status) VALUES (?,?,'unresolved')
            ON CONFLICT(id) DO NOTHING''', ('institution-directory:' + identity, json.dumps(payload, ensure_ascii=False)))
    return identity


def _directory_website(item, definition, policy):
    reader = validate_detail_reader(definition['detail_reader']) if 'detail_reader' in definition else None
    detail = fetch(item['url'], timeout=policy['request_timeout_seconds'])
    digest = hashlib.sha256(detail).hexdigest()
    archive = archive_response('institution_directory_details', detail, digest)
    if reader is not None:
        from collectors.html_encoding import strict_html
        parser = DirectoryDetail(reader)
        parser.feed(strict_html(detail))
        if parser.scopes != 1 or len(parser.identities) != 1 or _identity(parser.identities[0]) != _identity(item['label']):
            raise ValueError('Directory detail institution identity is missing or conflicting')
        websites = {url for href, label in parser.links
                    if _identity(label) == _identity(reader['website_label'])
                    and (url := public_https(urljoin(item['url'], href))) is not None
                    and url != item['url']}
        if len(websites) != 1:
            raise ValueError('Directory detail official website is missing or ambiguous')
        website = websites.pop()
        evidence = {'url': item['url'], 'sha256': digest, 'archive_key': archive,
                    'reader': dict(reader), 'identity': parser.identities[0], 'website_url': website}
        return {**item, 'url': website, 'directory_detail': evidence}
    from collectors.protocols import Links
    parser = Links()
    parser.feed(detail.decode('utf-8', errors='replace'))
    acronym = re.search(r'\(([A-Z][A-Z0-9-]{1,15})\)', item['label'])
    if acronym is None:
        raise ValueError('Directory detail lacks a literal institution acronym')
    identity = re.sub('[^a-z0-9]', '', acronym[1].lower())
    for href, label, _ in parser.links:
        url = public_https(urljoin(item['url'], href))
        if (url is not None and public_https(label.strip().rstrip('/')) == url.rstrip('/')
                and identity in re.sub('[^a-z0-9]', '', urlsplit(url).hostname)
                and urlsplit(url).hostname != urlsplit(definition['url']).hostname):
            return {**item, 'url': url, 'directory_detail': {'url': item['url'], 'sha256': digest, 'archive_key': archive}}
    raise ValueError('Directory detail has no identity-matched official website')


def _municipality_index(repo, definition):
    if definition['jurisdiction'] != 'municipal':
        return {}
    index = {}
    with repo.connection() as db:
        rows = db.execute("SELECT id,payload FROM registry_territories WHERE kind='municipal' AND state=?", (definition['state'],))
        for row in rows:
            index.setdefault(normalized(json.loads(row['payload'])['name']), []).append(row['id'])
    return index


def _municipal_scope(municipalities, item, definition):
    if definition['jurisdiction'] != 'municipal':
        return definition
    matches = municipalities.get(normalized(item['label']), [])
    return {**definition, 'municipality_id': matches[0]} if len(matches) == 1 else None
