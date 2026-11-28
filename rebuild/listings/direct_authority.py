"""Resolve exact current C2 authority for reviewed direct PDF acquisitions."""
from datetime import date, datetime, timezone
import re
from urllib.parse import urlsplit

from rebuild.core.encoding import canonical, digest
from rebuild.core.urls import source_url
from rebuild.inventory.qualifications import exact_issue
from rebuild.publishers.publisher import current_anchor
from rebuild.publishers.authority import lock as authority_lock

ADAPTER = 'qualified-direct-pdf-v1'


def validate_configuration(inputs):
    """Require a bounded reviewed C2 policy and one exact official PDF URL."""
    if (type(inputs) is not dict or set(inputs) != {'adapter', 'revision', 'pages', 'direct'}
            or inputs['adapter'] != ADAPTER or len(canonical(inputs)) > 128000
            or type(inputs['direct']) is not dict or set(inputs['direct']) != {'qualification_id', 'policy'}
            or not isinstance(inputs['direct']['qualification_id'], str)
            or not re.fullmatch(r'[a-f0-9]{64}', inputs['direct']['qualification_id'])):
        raise ValueError('Exact qualified direct PDF configuration required')
    policy = inputs['direct']['policy']
    if type(policy) is not dict or set(policy) != {'schema_version', 'institution', 'relationship', 'reader'} or policy['schema_version'] != 1:
        raise ValueError('Reviewed C2 exact-issue policy required')
    required = {'institution': ('institution_id', 'name', 'directory_scope_key', 'directory_provider', 'directory_native_id', 'directory_policy_digest'),
                'relationship': ('publisher_key', 'publisher_name', 'publisher_url', 'act_scope', 'effective_from', 'effective_until'),
                'reader': ('issuing_authority', 'act_identifier', 'act_date', 'publication_date', 'gazette_name', 'section', 'page_digest', 'source_url')}
    for group, keys in required.items():
        if type(policy[group]) is not dict or any(not isinstance(policy[group].get(key), str) or not 1 <= len(policy[group][key]) <= 2048 for key in keys):
            raise ValueError('Bounded exact C2 identity fields required')
    reader, rel = policy['reader'], policy['relationship']
    if (inputs['pages'] != [reader['source_url']] or type(reader.get('page')) is not int or not 1 <= reader['page'] <= 2000
            or not re.fullmatch(r'[a-f0-9]{64}', reader['page_digest'])
            or rel['effective_from'] != reader['publication_date'] or rel['effective_until'] != reader['publication_date']
            or reader['gazette_name'] != rel['publisher_name']
            or urlsplit(reader['source_url']).hostname != urlsplit(rel['publisher_url']).hostname):
        raise ValueError('Direct URL, digest and dated C2 scope must agree exactly')
    source_url(reader['source_url'])
    for value in (reader['act_date'], reader['publication_date']):
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError('Canonical exact-issue dates required')


def authority(connection, inputs, *, historical=False):
    """Validate retained C2 identity and, for current use, its latest authority under writer fences."""
    validate_configuration(inputs)
    configuration = inputs['direct']
    policy, qid = configuration['policy'], configuration['qualification_id']
    issuer, rel, reader = (policy[key] for key in ('institution', 'relationship', 'reader'))
    if not historical:
        authority_lock(connection, policy)
        revision = current_anchor(connection, policy)
        selected = exact_issue(connection, policy, {issuer['directory_scope_key']: {'state': 'observed'}}, {issuer['institution_id']})
        if (selected.get('reader_state'), selected.get('qualification_id'), selected.get('current_directory_revision')) != ('verified', qid, revision):
            raise ValueError('Direct C2 qualification is superseded, ambiguous or outside the current directory')
    row = connection.execute('''SELECT q.relationship_id,r.reviewed_policy_digest,r.directory_revision,
        q.page_digest,q.evidence->>'source_url',q.publication_date,q.section,q.page,q.act_identifier,q.act_date,q.issuing_authority
        FROM public.dentro_iaia_reader_qualification q JOIN public.dentro_iaia_publisher_relationship r USING(relationship_id)
        WHERE q.qualification_id=%s''', (qid,)).fetchone()
    if row is None:
        raise ValueError('Stored exact C2 qualification required')
    relationship = digest(canonical({'policy_digest': digest(canonical(policy)), 'directory_revision': row[2]}))
    expected_qid = digest(canonical({'relationship_id': relationship, 'reader': reader}))
    if (row[0], row[1], qid, *row[3:]) != (relationship, digest(canonical(policy)), expected_qid, reader['page_digest'],
            reader['source_url'], date.fromisoformat(reader['publication_date']), reader['section'], reader['page'],
            reader['act_identifier'], date.fromisoformat(reader['act_date']), reader['issuing_authority']):
        raise ValueError('Stored C2 qualification differs from the reviewed exact source')
    return qid


def validate_receipt(receipt, configuration, raw=None):
    """Bind a direct transport receipt to the already qualified exact PDF bytes and URL."""
    reader = configuration['policy']['reader']
    url = reader['source_url']
    if (type(receipt) is not dict or receipt.get('requested_url') != url or receipt.get('url') != url
            or receipt.get('hops') != [{'url': url, 'status': 200}]
            or receipt.get('content_type') != 'application/pdf' or receipt.get('sha256') != reader['page_digest']
            or not isinstance(receipt.get('retrieved_at'), str)):
        raise ValueError('Exact qualified direct PDF receipt required; changed bytes need fresh C2 review')
    acquired = datetime.fromisoformat(receipt['retrieved_at'])
    if acquired.tzinfo is None or acquired.utcoffset() != timezone.utc.utcoffset(acquired):
        raise ValueError('UTC direct acquisition timestamp required')
    if raw is not None and (not isinstance(raw, bytes) or not 0 < len(raw) <= 3 * 1024 * 1024
            or not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-1024:] or digest(raw) != reader['page_digest']):
        raise ValueError('Direct PDF bytes differ from the exact qualification')
