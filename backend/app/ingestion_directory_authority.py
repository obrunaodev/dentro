"""Verify issuer authority from a configured independent directory and gazette hierarchy."""
import json
import re
from html.parser import HTMLParser

from collectors.archive import read_public_archive
from collectors.banks import normalized
from .discovery_provider import public_https
from .ingestion_directory_evidence import verify_directory_issuer
from .ingestion_employers import issuer_name_key
from .ingestion_storage import identity

METHOD = 'archived_independent_issuer_directory'


def verify_directory_authority(db, entry, proof):
    """Revalidate the configured directory, archived pages, issuer and HTTPS website."""
    if not isinstance(entry, dict) or not isinstance(proof, dict):
        raise ValueError('Invalid independent authority proof')
    policy = db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()
    if policy is None or identity(json.loads(policy['payload']).get('independent_issuer_directory', {})) != proof.get('directory_config_hash'):
        return None
    search = db.execute('SELECT state,payload FROM ingestion_issuer_directory_searches WHERE id=?', (proof.get('search_id'),)).fetchone()
    if search is None or search['state'] != 'matched':
        return None
    data = json.loads(search['payload'])
    if identity(data) != proof.get('search_hash'):
        return None
    matches = [item for item in data.get('results', []) if item.get('state') == 'matched']
    if len(matches) != 1:
        return None
    record = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?',
                        (proof.get('record_source_id'), proof.get('record_key'))).fetchone()
    if record is None or record['revision'] != proof.get('record_revision'):
        return None
    record = json.loads(record['payload'])
    parent = db.execute('SELECT payload FROM registry_sources WHERE id=?', (proof.get('parent_source_id'),)).fetchone()
    if parent is None:
        return None
    parent = json.loads(parent['payload'])
    from .ingestion_registry import reader_status
    reader = reader_status(db, proof['record_source_id'])
    channel = db.execute('SELECT payload FROM ingestion_channels WHERE id=?', (reader['channel_id'],)).fetchone() if reader['channel_id'] else None
    if (parent.get('kind') != 'gazette' or parent.get('jurisdiction') != 'federal' or parent.get('branch') != 'executive'
            or entry.get('geography') != parent.get('geography')
            or reader['state'] != 'enumeration_ready' or channel is None
            or json.loads(channel['payload']).get('registry_source_id') != proof.get('parent_source_id')):
        return None
    from .ingestion_authority import _archived_record, qualified_definition
    try:
        _archived_record(record, qualified_definition(parent))
    except (KeyError, ValueError, OSError, TypeError):
        return None
    hierarchy = record.get('institution')
    if (not isinstance(hierarchy, str) or record.get('field_evidence', {}).get('institution', {}).get('literal') != hierarchy
            or not re.match(r'^ministerio\s+(?:da|do|de)\s+', normalized(hierarchy))):
        return None
    stored = matches[0]
    archives = stored['archives']
    try:
        read = lambda item: read_public_archive(item['archive_key'], item['sha256'], 10 * 1024 * 1024)[1]
        directory = verify_directory_issuer(read(archives['root']), [read(page) for page in archives['pages']],
                                            read(archives['detail']), proof['state_name'], hierarchy)
        homepage = read(proof['homepage'])
    except (KeyError, ValueError, OSError, TypeError):
        return None
    if (directory is None or directory != stored['proof'] or public_https(directory['website_literal']) != entry.get('url')
            or proof.get('homepage', {}).get('url') != entry.get('url')
            or proof.get('state_name') not in data.get('regions', [])):
        return None
    if (entry.get('kind') != 'institution' or entry.get('jurisdiction') != 'federal' or entry.get('branch') != 'executive'
            or proof.get('organization_id') != entry.get('institution_id')
            or issuer_name_key(directory['issuer']) != issuer_name_key(proof.get('legal_name', ''))
            or not homepage_names_issuer(homepage, directory['issuer'])):
        return None
    return proof.get('parent_source_id')


def homepage_names_issuer(body, legal_name):
    """Require the TLS-fetched homepage title to contain the independently named issuer."""
    if not isinstance(body, bytes) or not isinstance(legal_name, str) or not legal_name.strip():
        raise ValueError('Invalid institution homepage evidence')
    from collectors.html_encoding import strict_html
    parser = _Title()
    parser.feed(strict_html(body))
    if len(parser.values) != 1:
        return False
    tokens = re.findall(r'[a-z0-9]+', issuer_name_key(legal_name))
    pattern = r'(?<![a-z0-9])' + r'[\s,.]+'.join(map(re.escape, tokens)) + r'(?![a-z0-9])'
    return len(tokens) >= 3 and re.search(pattern, normalized(parser.values[0])) is not None


class _Title(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active, self.parts, self.values = False, [], []

    def handle_starttag(self, tag, attrs):
        if tag == 'title':
            self.active, self.parts = True, []

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'title' and self.active:
            self.values.append(''.join(self.parts))
            self.active = False
