"""Qualify the complete amendment series for an approved department opening."""

import argparse
from datetime import date
import json
from pathlib import Path
import re
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID

from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.workplace_amendments import _official_index
from rebuild.institutions.source import canonical, digest
from rebuild.events.act_snapshots import _lock
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.events.lifecycle_document_scope import is_opening
from rebuild.listings.dossier_signed_documents import current
from rebuild.listings.pilot_schedule import PROFILES
from rebuild.listings.range_department_amendments import _ROW, read_amendments
from rebuild.listings.range_department_roster import DepartmentOpening, _member_notice
from rebuild.listings.range_http import issuer_contexts
from rebuild.listings.range_unimontes_active import _pdf


def qualify(opening, artifacts, *, tls_issuers=None):
    """Bind every numbered amendment from the approved department index to exact opening bytes."""
    profiles = json.loads(PROFILES.read_bytes())['profiles'].values()
    owned = [profile for profile in profiles if profile.get('institution', {}).get('institution_id')
             == opening['identity']['issuer_id'] and profile.get('protocol') == 'dated-registration-roster']
    if len(owned) != 1 or not opening['facts'].get('department_index_url'):
        raise ValueError('Expected one approved department directory')
    profile, = owned
    host = urlsplit(opening['source']['url']).hostname
    if host not in profile['hosts']:
        raise ValueError('Opening host is outside the registered source profile')
    contexts = issuer_contexts(tls_issuers, set(profile['hosts'])) if tls_issuers else None
    deadline = monotonic() + 150
    fetch, member, root, department = _official_index(opening, artifacts, deadline, contexts)
    today = date.today()
    serial, year, day, url, related, full = _member_notice(member, department, today)
    if (member.url != root or (f'{serial}/{year}', day, url) != (
            opening['identity']['identifier'], opening['published_on'], opening['source']['url'])):
        raise ValueError('Registered department opening has changed')
    _, checksum = _pdf(fetch, member, url, deadline)
    if checksum != opening['source']['document_digest']:
        raise ValueError('Department opening differs from the signed PDF')
    if any(re.search(r'\b(?:anulacao|revogacao|ato complementar)\b', label) for _, label in related):
        raise ValueError('Department index contains an additional operative act')
    rows = [_ROW.fullmatch(label) for _, label in related if re.match(r'^\d+[ªa] retificacao\b', label)]
    if any(row is None or row[2] != serial or row[3] not in (None, year) for row in rows):
        raise ValueError('Department index includes an unresolved amendment row')
    numbers = sorted(int(row[1]) for row in rows)
    if not numbers or numbers != list(range(1, len(numbers)+1)) or len(numbers) > 18:
        raise ValueError('Official department amendment series is incomplete')
    result = {'official_acts':[], 'gaps':[]}
    read_amendments(result, fetch, DepartmentOpening(opening, member, related, full), profile['institution'],
                    (date.fromisoformat(day), today), today, deadline, version=2)
    if result['gaps'] or len(result['official_acts']) != len(numbers):
        raise ValueError('Department amendment coverage incomplete: '+json.dumps(result['gaps'], ensure_ascii=False))
    ordered = sorted(result['official_acts'], key=lambda evidence:evidence['published_on'])
    last = ordered[-1]
    last['facts']['campus_chain'] = {
        'count': len(ordered),
        'digest': digest(canonical([act['source']['document_digest'] for act in ordered])),
        'index_digest': digest(member.raw),
    }
    return ordered


def _publish(connection, contest, before, acts):
    with connection.transaction():
        keys = {act_key(identity) for act in acts for identity in [act['identity'], *act['references']]}
        for key in sorted(keys):
            _lock(connection, key)
        _lock(connection, str(contest))
        if current(connection, contest, lock=True) != before:
            raise ValueError('Signed dossier changed during qualification')
        existing = {act_key(act['identity']):act for act in before[1]['acts']}
        results = []
        for act in acts:
            saved = existing.get(act_key(act['identity']))
            chain = act['facts'].get('campus_chain')
            if chain and saved and saved['source']['document_digest'] == act['source']['document_digest']:
                prior = saved['facts'].get('campus_chain', {})
                if (chain['digest'], chain['count']) == (prior.get('digest'), prior.get('count')):
                    act = saved
            result = publish_act(connection, act, contest_id=contest)
            if result['status'] not in ('queued','replayed'):
                raise ValueError('Department amendment could not bind to the existing opening')
            results.append(result)
    return results


def main():
    """Qualify or send the complete chain through the normal signed act outbox."""
    from rebuild.listings.runner import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('contest', type=UUID)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--tls-issuers', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    args.artifacts.mkdir(parents=True, exist_ok=True)
    with connect() as connection:
        before = current(connection, args.contest)
        opening, = [act for act in before[1]['acts'] if is_opening(act)]
        acts = qualify(opening, args.artifacts, tls_issuers=args.tls_issuers)
        if args.apply:
            for result in _publish(connection, args.contest, before, acts):
                print(json.dumps(result), flush=True)
        else:
            print(json.dumps(acts, ensure_ascii=False))


if __name__ == '__main__':
    main()
