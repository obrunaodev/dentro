"""Capture one public directory independently of every other provider."""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import http.client
from pathlib import Path
import re
import time

from rebuild.institutions.directory_html import LAYOUTS
from rebuild.institutions.directory_siorg import LAYOUT as SIORG_LAYOUT, valid_policy as valid_siorg_policy
from rebuild.institutions.source import MAX_RESPONSE, ROOT, decode, fetch
from rebuild.core.encoding import canonical, digest
from rebuild.core.urls import source_url

MAX_FILE = 2 * MAX_RESPONSE
LIMIT = 30


def policies():
    """Load checked-in boundaries and category rules, rejecting ambiguous scope definitions."""
    rules = decode((ROOT / 'directories.json').read_bytes())
    for key, p in rules.items():
        if key != p['key'] or not re.fullmatch('[a-z][a-z0-9-]{0,79}', key) or p['layout'] not in (*LAYOUTS, SIORG_LAYOUT):
            raise ValueError('Invalid directory scope')
        source_url(p['url'])
        if p['layout'] == SIORG_LAYOUT:
            if not valid_siorg_policy(p):
                raise ValueError('Invalid SIORG directory boundary')
        elif len(p['root']) != 1 or set(p['root']) - {'class','id'} or not p['groups']:
            raise ValueError('Invalid directory boundary')
        categories = p['compare'] + list(p['unassessed']) + list(p['inapplicable'])
        if len(categories) != len(set(categories)) or any(not re.fullmatch('[a-z_]+', f) for f in categories):
            raise ValueError('Ambiguous directory comparison categories')
        for group, pattern, family in p['name_rules']:
            if group != '*' and group not in p['groups'] or not re.fullmatch('[a-z_]+', family):
                raise ValueError('Unknown classification rule')
            re.compile(pattern)
    return rules


def envelope(policy, started):
    return {'schema_version':1, 'scope_key':policy['key'], 'policy_digest':digest(canonical(policy)),
            'started_at':started.isoformat(), 'url':policy['url']}


def acquire(policy):
    """Fetch one pinned public origin; retain a bounded unresolved attempt on failure."""
    if not isinstance(policy, dict):
        raise ValueError('Reviewed directory policy required')
    started = datetime.now(timezone.utc)
    packet = envelope(policy, started)
    try:
        document = fetch(policy, time.monotonic() + LIMIT)
    except (OSError, TimeoutError, ValueError, http.client.HTTPException):
        packet.update(outcome='unavailable', retrieved_at=datetime.now(timezone.utc).isoformat())
    else:
        packet.update(outcome='fetched', retrieved_at=document['retrieved_at'], document=document)
    return packet


def unpack(packet, policy):
    """Validate byte integrity and source/timing boundaries before accepting a capture."""
    if (not isinstance(packet, dict) or type(packet.get('schema_version')) is not int or packet['schema_version'] != 1
            or packet.get('scope_key') != policy['key'] or packet.get('url') != policy['url']
            or packet.get('policy_digest') != digest(canonical(policy))):
        raise ValueError('Directory capture does not match the reviewed scope/revision')
    fields = {'schema_version','scope_key','policy_digest','started_at','retrieved_at','url','outcome'}
    dates = [datetime.fromisoformat(packet[k]) for k in ('started_at', 'retrieved_at')]
    if (any(d.utcoffset() != timedelta(0) for d in dates) or dates[0] > dates[1]
            or (dates[1] - dates[0]).total_seconds() > (60 if packet['outcome']=='capture_timeout' else LIMIT + 15)
            or dates[1] > datetime.now(timezone.utc) + timedelta(seconds=5)):
        raise ValueError('Invalid directory capture interval')
    if packet['outcome'] in ('unavailable','capture_timeout') and set(packet) == fields:
        return None, {'url': policy['url']}
    if packet['outcome'] != 'fetched' or set(packet) != fields | {'document'}:
        raise ValueError('Invalid directory capture envelope')
    doc = packet['document']
    if (not isinstance(doc, dict) or set(doc) != {'url','source_key','retrieved_at','content_type','etag','last_modified','sha256','raw_base64'}
            or (doc['source_key'],doc['url'],doc['retrieved_at']) != (policy['key'],policy['url'],packet['retrieved_at'])
            or not isinstance(doc['content_type'], str) or any(v is not None and (not isinstance(v,str) or len(v)>1024)
                for v in (doc['content_type'], doc['etag'], doc['last_modified']))):
        raise ValueError('Invalid directory response metadata')
    raw = base64.b64decode(doc['raw_base64'], validate=True)
    if not 0 < len(raw) <= MAX_RESPONSE or digest(raw) != doc['sha256']:
        raise ValueError('Directory body integrity check failed')
    return raw, {k:v for k,v in doc.items() if k != 'raw_base64'}


def read_packet(path):
    """Read a bounded operator-controlled replay file; a hash alone does not authenticate it."""
    if not isinstance(path, Path) or not path.is_file() or not 0 < path.stat().st_size <= MAX_FILE:
        raise ValueError('Invalid directory capture file')
    return decode(path.read_bytes())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    rules = policies()
    parser.add_argument('--scope', choices=rules, required=True)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    packet = acquire(rules[args.scope])
    with args.destination.open('xb') as dest:
        dest.write(canonical(packet))
    print('Directory capture:', args.scope, packet['outcome'])
