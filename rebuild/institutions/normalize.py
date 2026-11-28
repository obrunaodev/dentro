"""Validate bounded provider evidence and keep legal classification independent."""
import base64
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import re
from urllib.parse import urljoin

if __package__:
    from .source import CAPTURE_SECONDS, MAX_CAPTURE, MAX_RESPONSE, canonical, decode, digest, source_url
else:
    from source import CAPTURE_SECONDS, MAX_CAPTURE, MAX_RESPONSE, decode
    from rebuild.core.encoding import canonical, digest
    from rebuild.core.urls import source_url

ENUMS = {
    'government_level': {'federal', 'state', 'federal_district', 'municipal', 'unknown'},
    'power': {'executive', 'legislative', 'judiciary', 'not_applicable', 'unknown'},
    'institution_type': {'presidency', 'prefeitura', 'legislative_house', 'court', 'accounts_court',
                         'public_prosecutor', 'indirect_employer', 'unknown'},
    'autonomy': {'constitutional', 'administrative', 'unknown'},
    'administration': {'direct', 'indirect', 'not_applicable', 'unknown'},
}
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}


def label(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 400 or value != value.strip():
        raise ValueError('Invalid institution label')
    if any(ord(character) < 32 for character in value):
        raise ValueError('Invalid institution label control character')
    return value


class EvidenceHTML(HTMLParser):
    """Collect complete element records; reject a truncated HTML envelope."""

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.stack, self.elements, self.words = [], [], []
        self.canonical_links, self.base_links, self.head_count = [], [], 0
        self.opened_html = self.opened_body = False
        self.closed_body = self.closed_html = False
        self.feed(text)
        self.close()
        if not self.closed_body or not self.closed_html:
            raise ValueError('Incomplete HTML document')

    def _record_link_context(self, tag, attrs):
        if tag == 'head':
            self.head_count += 1
        canonical_link = tag=='link' and any(key=='rel' and 'canonical' in (value or '').casefold().split()
                                              for key,value in attrs)
        if tag=='base' or canonical_link:
            in_head = not self.opened_body and [row['tag'] for row in self.stack] == ['html', 'head']
            attributes = dict(attrs)
            links = self.base_links if tag=='base' else self.canonical_links
            links.append((attributes,len(attributes)!=len(attrs),in_head))

    def handle_starttag(self, tag, attrs):
        if len(self.stack) >= 64 or len(self.elements) >= 50000:
            raise ValueError('HTML structure limit exceeded')
        if tag == 'html':
            if self.opened_html:
                raise ValueError('Duplicate HTML envelope')
            self.opened_html = True
        if tag == 'body':
            if not self.opened_html or self.opened_body:
                raise ValueError('Invalid HTML body envelope')
            self.opened_body = True
        if self.closed_html or (self.closed_body and tag != 'html'):
            raise ValueError('Ambiguous or malformed HTML document')
        self._record_link_context(tag, attrs)
        row = {'tag': tag, 'attrs': dict(attrs), 'parts': [], 'ambiguous': len(dict(attrs)) != len(attrs)}
        if tag in VOID:
            self.elements.append(row)
        else:
            self.stack.append(row)

    def handle_startendtag(self, tag, attrs):
        if tag in ('html', 'body') or self.closed_body or len(self.elements) >= 50000:
            raise ValueError('Malformed self-closing HTML element')
        self._record_link_context(tag, attrs)
        self.elements.append({'tag': tag, 'attrs': dict(attrs), 'parts': [], 'ambiguous': len(dict(attrs)) != len(attrs)})

    def handle_data(self, data):
        if not any(item['tag'] in ('script', 'style') for item in self.stack):
            self.words.append(data)
            for row in self.stack:
                row['parts'].append(data)

    def handle_endtag(self, tag):
        if (self.closed_html or (tag == 'body' and self.closed_body) or (tag == 'html' and not self.closed_body)
                or (tag == 'html' and not self.opened_html) or (tag == 'body' and not self.opened_body)):
            raise ValueError('Malformed HTML envelope')
        if tag == 'body':
            self.closed_body = True
        if tag == 'html':
            self.closed_html = True
        matches = [i for i, row in enumerate(self.stack) if row['tag'] == tag]
        if matches:
            index = matches[-1]
            self.elements.extend(self.stack[index:])
            del self.stack[index:]


def select(tree, selector, *, unique=False):
    """Read the approved field from a selected complete HTML element."""
    if not isinstance(selector, dict) or set(selector) != {'tag', 'attrs', 'occurrence', 'value'}:
        raise ValueError('Invalid HTML record locator')
    if not isinstance(selector['attrs'], dict) or type(selector['occurrence']) is not int:
        raise ValueError('Invalid HTML record selection')
    matches = [row for row in tree.elements if row['tag'] == selector['tag']
               and all(row['attrs'].get(key) == value for key, value in selector['attrs'].items())]
    if unique and len(matches) != 1:
        raise ValueError('Institution record locator absent or ambiguous')
    index = selector['occurrence']
    if not matches or not -len(matches) <= index < len(matches):
        raise ValueError('Institution record locator absent')
    row = matches[index]
    # Real directories contain malformed navigation widgets; selected record attributes must be unambiguous.
    if row['ambiguous']:
        raise ValueError('Ambiguous institution record attributes')
    field = selector['value']
    if field == 'text':
        value = ' '.join(' '.join(row['parts']).split())
    else:
        value = row['attrs'].get(field)
    if not isinstance(value, str) or not 0 < len(value) <= 8192:
        raise ValueError('Invalid selected evidence value')
    return value, row


def pointer(document, path):
    if not isinstance(path, list) or not path or len(path) > 12:
        raise ValueError('Invalid JSON record locator')
    value = document
    for key in path:
        if not isinstance(value, dict) or key not in value:
            raise ValueError('JSON record locator absent')
        value = value[key]
    return value


def evidence_documents(snapshot, registry):
    if (not isinstance(snapshot, dict) or type(snapshot.get('schema_version')) is not int or snapshot['schema_version'] != 1
            or snapshot.get('registry_sha256') != digest(canonical(registry))):
        raise ValueError('Capture registry revision mismatch')
    expected = {item['key']: item for item in registry['sources']}
    if len(expected) != len(registry['sources']) or not isinstance(snapshot.get('documents'), list):
        raise ValueError('Invalid evidence source set')
    if any(item['format'] not in ('json', 'html') or item['decoding'] not in ('utf-8', 'windows-1252') for item in expected.values()):
        raise ValueError('Unsupported source format or character decoding')
    documents, dates = {}, []
    for item in snapshot['documents']:
        key = item['source_key']
        if key not in expected or key in documents or item['url'] != expected[key]['url']:
            raise ValueError('Unexpected or duplicate evidence source')
        source_url(item['url'])
        raw = base64.b64decode(item['raw_base64'], validate=True)
        if not 0 < len(raw) <= MAX_RESPONSE or digest(raw) != item['sha256']:
            raise ValueError('Raw source digest mismatch')
        date = datetime.fromisoformat(item['retrieved_at'])
        if date.tzinfo is None or date.utcoffset() != timedelta(0) or date > datetime.now(timezone.utc) + timedelta(seconds=30):
            raise ValueError('UTC nonfuture retrieval timestamp required')
        text = raw.decode(expected[key]['decoding'])
        parsed = decode(raw) if expected[key]['format'] == 'json' else EvidenceHTML(text)
        for header in ('content_type', 'etag', 'last_modified'):
            if item[header] is not None and (not isinstance(item[header], str) or len(item[header]) > 1024):
                raise ValueError('Invalid response metadata')
        media_type = item['content_type'].split(';')[0].strip().lower()
        if media_type != {'json': 'application/json', 'html': 'text/html'}[expected[key]['format']]:
            raise ValueError('Source content type differs from expected format')
        dates.append(date)
        documents[key] = {'metadata': {k: v for k, v in item.items() if k != 'raw_base64'},
                          'raw': raw, 'parsed': parsed, 'text': text}
    if set(documents) != set(expected) or not dates or len(canonical(snapshot)) > MAX_CAPTURE:
        raise ValueError('Incomplete institution source cohort')
    if (max(dates) - min(dates)).total_seconds() > CAPTURE_SECONDS + 10:
        raise ValueError('Evidence capture interval exceeded')
    return documents, min(dates), max(dates)


def _reviewed_base(document, expected):
    links = document['parsed'].base_links
    if expected is None:
        return not links
    if links!=[({'href':expected},False,True)]:
        return False
    try:
        base = source_url(expected)
    except ValueError:
        return False
    primary = document['metadata']['url']
    # A reviewed template base is only observed. Identity and membership always use absolute URIs.
    return ('?' not in expected and re.fullmatch(r'/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*/?',base.path) is not None
            and (expected==primary or expected.startswith(primary.rstrip('/')+'/')))


def _canonical_profile_uri(document, expected_base=None):
    tree = document['parsed']
    # The capture URI is the identity. A page cannot substitute a different resolution base.
    if not _reviewed_base(document,expected_base) or tree.head_count != 1 or len(tree.canonical_links) != 1:
        raise ValueError('An unambiguous profile canonical link and exact base policy are required')
    attrs, ambiguous, in_head = tree.canonical_links[0]
    native = attrs.get('href')
    if (ambiguous or not in_head or attrs['rel'].casefold().split() != ['canonical']
            or native != document['metadata']['url'] or any(char in native for char in '?#\\')):
        raise ValueError('Profile canonical link must equal the exact captured HTTPS profile URI')
    source_url(native)
    return native


def verified_legacy_profile(href, profile, upgrade):
    """Check the exact captured HTTPS counterpart of a printed legacy HTTP member URI."""
    if (not isinstance(href,str) or not href.startswith('http://')
            or not isinstance(profile,dict) or not isinstance(upgrade,dict)):
        return False
    https = 'https://' + href[len('http://'):]
    try:
        url = source_url(https)
    except ValueError:
        return False
    if (url.port is not None or any(char in href for char in '?#\\')
            or not re.fullmatch(r'/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*/?',url.path)):
        return False
    profile_digest = profile.get('sha256')
    return (profile.get('url') in (https,https.removesuffix('/')) and upgrade.get('url')==https
            and isinstance(profile_digest,str) and re.fullmatch(r'[a-f0-9]{64}',profile_digest) is not None
            and upgrade.get('sha256')==profile_digest)


def _profile_membership(membership, document, documents, canonical_profile):
    directory = documents[membership['source_key']]
    legacy = 'https_upgrade_source_key' in membership
    base = membership.get('directory_base_url')
    if ((base is not None and (not legacy or base!=directory['metadata']['url']))
            or canonical_profile and (not _reviewed_base(directory,base)
                                      or directory['metadata']['url']==document['metadata']['url'])):
        raise ValueError('Canonical profile membership requires a separate directory and exact base policy')
    directory_name,anchor = select(directory['parsed'],membership['selector'],unique=canonical_profile)
    href = anchor['attrs'].get('href')
    if not href or canonical_profile and anchor['tag']!='a':
        raise ValueError('Canonical profile membership requires an exact directory anchor')
    profile = document['metadata']
    if not legacy:
        return directory_name,urljoin(directory['metadata']['url'],href)==profile['url']
    upgrade = documents.get(membership['https_upgrade_source_key'])
    if (not canonical_profile or membership['selector']['attrs'].get('href')!=href
            or upgrade is None or upgrade is document or upgrade is directory
            or upgrade['raw']!=document['raw'] or not verified_legacy_profile(href,profile,upgrade['metadata'])):
        raise ValueError('Legacy directory membership requires identical captured HTTPS profile evidence')
    return directory_name,True


def record_evidence(record, documents):
    document = documents[record['source_key']]
    locator = record['locator']
    if record['identity_kind'] not in ('native_code', 'record_uri'):
        raise ValueError('Unsupported provider identity kind')
    canonical_profile = 'canonical_link' in locator
    name_locator = locator['name']
    profile_base = locator.get('profile_base_url')
    if profile_base is not None and (not canonical_profile or not locator.get('membership')
            or any('https_upgrade_source_key' not in item for item in locator['membership'])):
        raise ValueError('A reviewed profile base requires an explicit legacy membership')
    if canonical_profile and (locator['canonical_link'] is not True or locator['format'] != 'html'
                              or record['identity_kind'] != 'record_uri' or 'identity_attribute' in locator
                              or not isinstance(name_locator, dict)
                              or name_locator.get('tag') not in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6')
                              or name_locator.get('value') != 'text'
                              or record['provenance_kind'] == 'directory_member' and not locator.get('membership')):
        raise ValueError('Canonical profile evidence requires one reviewed HTML heading and URI')
    if locator['format'] == 'html':
        name, row = select(document['parsed'], name_locator, unique=canonical_profile)
        if canonical_profile:
            native = _canonical_profile_uri(document,profile_base)
        elif record['identity_kind'] == 'record_uri':
            native = urljoin(document['metadata']['url'], row['attrs'][locator['identity_attribute']])
        else:
            identity_text, _ = select(document['parsed'], locator['identity'])
            matches = re.findall(locator['identity_pattern'], identity_text)
            if len(matches) != 1:
                raise ValueError('Native provider identity missing or ambiguous')
            native = matches[0]
        for proof in locator['proofs']:
            if proof['match'] not in ('equals', 'token'):
                raise ValueError('Invalid native provider proof operation')
            actual, _ = select(document['parsed'], proof['selector'])
            if proof['match'] == 'equals' and actual != proof['expected']:
                raise ValueError('Native provider identity proof mismatch')
            if proof['match'] == 'token' and proof['expected'] not in actual.split():
                raise ValueError('Native provider identity token absent')
    elif locator['format'] == 'json':
        name = label(pointer(document['parsed'], locator['name']))
        native = pointer(document['parsed'], locator['identity'])
        for path, expected in locator['proofs']:
            actual = pointer(document['parsed'], path)
            if type(actual) is not type(expected) or actual != expected:
                raise ValueError('Provider classification proof mismatch')
    else:
        raise ValueError('Unsupported record evidence format')
    if native != record['native_id']:
        raise ValueError('Provider identity differs from selected record')
    for membership in locator.get('membership', []):
        directory_name,matches = _profile_membership(membership,document,documents,canonical_profile)
        if not matches or directory_name != name:
            raise ValueError('Directory membership differs from institution record')
    if record['identity_kind'] == 'record_uri':
        parsed = source_url(native.replace('http://', 'https://', 1))
        if re.fullmatch(r'[0-9.]+', parsed.hostname) or parsed.hostname in ('localhost', 'localhost.localdomain'):
            raise ValueError('Public institution record URI required')
    return label(name)


def normalize(snapshot, registry):
    """Produce stable provider-keyed seeds only after validating all evidence."""
    if (not isinstance(registry, dict) or type(registry.get('schema_version')) is not int
            or registry['schema_version'] != 1 or not 1 <= len(registry['records']) <= 1000):
        raise ValueError('Invalid reviewed institution registry')
    documents, first, last = evidence_documents(snapshot, registry)
    source_providers = {item['key']: item['provider'] for item in registry['sources']}
    provider_ids = {item['provider'] for item in registry['provider_authority']}
    if not provider_ids or len(provider_ids) != len(registry['provider_authority']) or not set(source_providers.values()).issubset(provider_ids):
        raise ValueError('Unreviewed or duplicate source provider')
    records, identities = [], set()
    for record in registry['records']:
        provider, native = label(record['provider']), label(record['native_id'])
        if source_providers[record['source_key']] != provider:
            raise ValueError('Institution provider differs from source namespace')
        identity = 'institution:' + digest((provider + '\0' + native).encode())
        if identity in identities:
            raise ValueError('Duplicate provider-native institution identity')
        identities.add(identity)
        if record['provenance_kind'] not in ('directory_member', 'first_party_self_description', 'website_branding'):
            raise ValueError('Unsupported institutional provenance kind')
        if record['discovery_status'] not in ('unqualified_seed', 'site_owner_candidate'):
            raise ValueError('Invalid institutional discovery status')
        if record['provenance_kind'] == 'website_branding' and record['discovery_status'] != 'site_owner_candidate':
            raise ValueError('Website branding is only a site owner candidate')
        attributes = record['attributes']
        if set(attributes) != set(ENUMS) or any(attributes[key] not in allowed for key, allowed in ENUMS.items()):
            raise ValueError('Unknown institutional classification')
        jurisdiction = record['jurisdiction_id']
        if jurisdiction is not None and not re.fullmatch(r'ibge:(uf:[0-9]{2}|locality:[0-9]{7})', jurisdiction):
            raise ValueError('Invalid jurisdiction reference')
        basis = record['jurisdiction_basis']
        if basis not in ('not_asserted', 'directory_scope', 'institution_statement') or (jurisdiction is None) != (basis == 'not_asserted'):
            raise ValueError('Jurisdiction must state its evidence basis')
        if attributes['government_level'] == 'municipal' and attributes['power'] == 'judiciary':
            raise ValueError('Municipal judiciary cannot be inferred')
        covered = set()
        for proof in record['classification_evidence']:
            if (not isinstance(proof['exact_fragment'], str) or not 1 <= len(proof['exact_fragment']) <= 8192
                    or not isinstance(proof['fields'], list) or not proof['fields']
                    or not set(proof['fields']).issubset(set(ENUMS) | {'jurisdiction_id'})):
                raise ValueError('Invalid reviewed classification evidence')
            text = documents[proof['source_key']]['text']
            if proof['exact_fragment'] not in text:
                raise ValueError('Reviewed classification evidence absent')
            covered.update(proof['fields'])
        required = {key for key, value in attributes.items() if value != 'unknown'}
        if jurisdiction is not None:
            required.add('jurisdiction_id')
        if not required.issubset(covered):
            raise ValueError('Institution classification lacks reviewed evidence')
        records.append({'institution_id': identity, 'provider': provider, 'native_id': native,
                        'name': record_evidence(record, documents), **attributes,
                        'jurisdiction_id': jurisdiction, 'provenance_kind': record['provenance_kind'],
                        'jurisdiction_basis': basis,
                        'discovery_status': record['discovery_status'],
                        'evidence': {'source_key': record['source_key'], 'locator': record['locator'],
                                     'classification_evidence': record['classification_evidence']}})
    records.sort(key=lambda row: row['institution_id'])
    metadata = [documents[key]['metadata'] for key in sorted(documents)]
    # Retrieval observations are receipts; immutable snapshot identity excludes their timestamps.
    contents = {'registry': registry, 'documents': [{k: v for k, v in item.items() if k != 'retrieved_at'} for item in metadata]}
    return {'snapshot_digest': digest(canonical(contents)), 'registry': registry, 'documents': documents,
            'metadata': metadata, 'first_retrieved_at': first, 'last_retrieved_at': last, 'records': records}
