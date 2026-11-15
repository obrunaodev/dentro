"""Report observed institutions separately from unknown inventory coverage."""
import json
from urllib.parse import urlsplit, urlunsplit

from .ingestion_authority import _authority_chain, _directory_identity_matches
from .ingestion_registry import _reader_fingerprint, reader_status
from .ingestion_storage import identity

MAX_INSTITUTIONS = 200


def account_inventory_ledger(repo, preferences):
    """Report evidenced directory observations for the account's saved scope."""
    if not isinstance(preferences, dict):
        raise ValueError('Invalid inventory scope')
    if not preferences.get('configured'):
        return _receipt([], [], False)
    with repo.connection() as db:
        policies = _directories(db)
        targets, truncated = _selected_targets(repo, db, preferences)
        directories, observations, present, observations_truncated = [], [], set(), False
        for row in targets:
            target = json.loads(row['payload'])
            policy = policies.get(target.get('directory_id'))
            if not _directory_matches(target, policy, preferences):
                continue
            present.add(target.get('directory_id'))
            result = json.loads(row['result']) if row['result'] else {}
            directory = _directory_receipt(db, row, target, result, policy)
            directories.append(directory)
            if result.get('handoff_state') != 'requested' or not directory['evidence_current']:
                continue
            if isinstance(result.get('observed_institutions'), list):
                items = result['observed_institutions']
                for item in items:
                    item['sha256'] = directory['sha256']
                    item['archive_key'] = directory['archive_key']
                    item['source_url'] = directory['source_url']
            elif policy and policy.get('detail_pages') is not True:
                items, directory['records_truncated'], invalid, _ = _direct_inventory(
                    db, directory, max(0, MAX_INSTITUTIONS - len(observations)))
                observations_truncated |= directory['records_truncated']
                directory['unassigned_rows_present'] |= invalid
            else:
                continue
            directory['pending_detail_count'] = 0
            pending_details = set(result.get('pending_detail_urls', []))
            for item in items:
                if (_matches(item.get('scope', {}), preferences)
                        and _claim_matches_directory(item['scope'], target)):
                    if len(observations) >= MAX_INSTITUTIONS:
                        observations_truncated = True
                        directory['pending_detail_count'] = None
                        break
                    directory['pending_detail_count'] += int(item.get('detail_url') in pending_details)
                    observations.append(_observation(db, directory, item))
        for key, policy in policies.items():
            if policy is not None and not truncated and key not in present and _directory_matches(policy, policy, preferences):
                directories.append({'directory_id': key, 'target_id': None, 'status': 'missing_target',
                    'jurisdiction': policy.get('jurisdiction'), 'branch': policy.get('branch'),
                    'state': policy.get('state'), 'municipality_id': policy.get('municipality_id'),
                    'source_url': None, 'configured_source_url': _display_url(policy.get('url')),
                    'evidence_current': False, 'enumeration_complete': False, 'inventory_state': 'missing_target'})
    return _receipt(directories, observations, truncated, observations_truncated)



def _display_url(value):
    if not isinstance(value, str):
        return None
    parts = urlsplit(value)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, '', ''))

def _directories(db):
    row = db.execute("SELECT payload FROM reference_datasets WHERE name='discovery_policy.json'").fetchone()
    if row is None:
        return {}
    policy = json.loads(row['payload'])
    directories = {}
    for item in policy.get('official_directories', []):
        key = item['id']
        directories[key] = None if key in directories else item
    return directories


def _directory_receipt(db, row, target, result, policy):
    directory = {'target_id': row['id'], 'directory_id': target.get('directory_id'),
        'jurisdiction': target.get('jurisdiction'), 'branch': target.get('branch'),
        'state': target.get('state'), 'municipality_id': target.get('municipality_id'),
        'status': row['status'], 'handoff_state': result.get('handoff_state'),
        'checked_at': row['updated_at'], 'source_url': _display_url(result.get('directory_url')),
        'configured_source_url': _display_url(policy.get('url')) if policy else None,
        'source_id': result.get('source_id'), 'registry_id': result.get('registry_id'),
        'sha256': result.get('sha256'), 'archive_key': result.get('archive_key'),
        'publisher_revision': result.get('publisher_revision'), 'reader_revision': result.get('reader_revision'),
        'next_page_url': _display_url(result.get('next_page_url')), 'pending_detail_count': None,
        'reason': result.get('reason') or result.get('last_failure', {}).get('error'),
        'unassigned_rows_present': bool(result.get('unresolved_directory_rows')),
        'enumeration_complete': False, 'listing_partitions': _listing_partitions(db, result.get('source_id'))}
    parent = db.execute('SELECT revision FROM registry_sources WHERE id=?', (result.get('registry_id'),)).fetchone()
    reader = reader_status(db, result['source_id']) if result.get('source_id') else None
    directory['evidence_current'] = bool(policy and parent and parent['revision'] == result.get('publisher_revision')
        and reader and reader['state'] == 'enumeration_ready' and reader['reader_revision'] == result.get('reader_revision')
        and result.get('directory_input_hash') == identity({'directory': policy, 'target': target})
        and _authority_chain(db, result['registry_id']))
    directory['inventory_state'] = ('blocked' if row['status'] == 'blocked' else
        'unread' if not result else 'stale_or_unsupported' if not directory['evidence_current'] else 'partial')
    return directory


def _listing_partitions(db, source):
    if not source:
        return []
    rows = db.execute('''SELECT lane,state,reason,cursor,checked_at,desired_generation,applied_generation
        FROM ingestion_listing_requests WHERE source_id=? ORDER BY lane LIMIT 4''', (source,)).fetchall()
    return [{'lane': row['lane'], 'state': row['state'], 'reason': row['reason'],
             'has_unread_cursor': row['cursor'] is not None, 'checked_at': row['checked_at'],
             'desired_generation': row['desired_generation'], 'applied_generation': row['applied_generation']}
            for row in rows]


def _selected_targets(repo, db, preferences):
    field = lambda name: repo._json_field(db, 'payload', name)
    states = [state['code'] for state in preferences.get('states', [])]
    cities = [city['id'] for state in preferences.get('states', []) for city in state.get('cities', [])]
    city_states = [state['code'] for state in preferences.get('states', []) if state.get('cities')]
    clauses, values = [], []
    if 'federal' in preferences.get('scopes', []):
        clauses.append(field('jurisdiction') + "='federal'")
    if 'state' in preferences.get('scopes', []) and states:
        clauses.append('(' + field('jurisdiction') + "='state' AND " + field('state') + ' IN (' + ','.join('?' for _ in states) + '))')
        values.extend(states)
    if 'municipal' in preferences.get('scopes', []) and cities:
        city_clause = field('municipality_id') + ' IN (' + ','.join('?' for _ in cities) + ')'
        statewide = '(' + field('municipality_id') + ' IS NULL AND ' + field('state') + ' IN (' + ','.join('?' for _ in city_states) + '))'
        clauses.append('(' + field('jurisdiction') + "='municipal' AND (" + city_clause + ' OR ' + statewide + '))')
        values.extend([*cities, *city_states])
    if not clauses or not preferences.get('branches'):
        return [], False
    query = 'SELECT id,payload,status,result,updated_at FROM discovery_targets WHERE ' + field('kind') + "='directory' AND (" + ' OR '.join(clauses) + ') ORDER BY id LIMIT 501'
    rows = db.execute(query, tuple(values)).fetchall()
    return rows[:500], len(rows) > 500


def _directory_matches(target, policy, preferences):
    jurisdiction = target.get('jurisdiction')
    if jurisdiction not in preferences.get('scopes', []):
        return False
    states = preferences.get('states', [])
    if jurisdiction == 'state' and target.get('state') not in {state['code'] for state in states}:
        return False
    if jurisdiction == 'municipal' and not any(target.get('state') == state['code'] and
            (target.get('municipality_id') in {city['id'] for city in state.get('cities', [])}
             or target.get('municipality_id') is None and state.get('cities')) for state in states):
        return False
    branches = {target.get('branch')}
    if isinstance(policy, dict):
        branches.update(policy.get('branch_markers', {}))
        branches.update(policy.get('label_branches', {}))
    return None in branches or bool(branches.intersection(preferences.get('branches', [])))


def _claim_matches_directory(claim, target):
    return all(target.get(key) is None or claim.get(key) == target[key]
               for key in ('jurisdiction', 'branch', 'state', 'municipality_id'))


def _matches(scope, preferences):
    jurisdiction = scope.get('jurisdiction')
    if jurisdiction not in preferences.get('scopes', []) or scope.get('branch') not in preferences.get('branches', []):
        return False
    if jurisdiction == 'federal':
        return True
    states = preferences.get('states', [])
    if jurisdiction == 'state':
        return scope.get('state') in {state['code'] for state in states}
    return jurisdiction == 'municipal' and any(scope.get('state') == state['code'] and scope.get('municipality_id') in
        {city['id'] for city in state.get('cities', [])} for state in states)


def _direct_inventory(db, directory, limit, after=''):
    source = directory['source_id']
    current_reader = reader_status(db, source)
    rows = db.execute('''SELECT record.record_key AS page_key,record.payload,(SELECT observation.rowid
        FROM discovery_record_observations link JOIN source_observations observation ON observation.rowid=link.observation_id
        WHERE link.source_id=record.source_id AND link.record_key=record.record_key AND link.revision=record.revision
        ORDER BY observation.rowid DESC LIMIT 1) AS observation
        FROM discovery_records record WHERE record.source_id=? AND record.record_key>? ORDER BY record.record_key LIMIT ?''',
        (source, after, limit + 1)).fetchall()
    items, invalid = [], False
    for row in rows[:limit]:
        if row['observation'] is None:
            invalid = True
            continue
        from .observation_consumers import consumer_observation
        loaded = consumer_observation(db, row['observation'], source)
        if loaded is None:
            invalid = True
            continue
        record, observation = json.loads(row['payload']), loaded['body']
        definition = observation.get('source_definition')
        claim, evidence = record.get('authority_claim'), record.get('listing_evidence')
        if (not isinstance(definition, dict) or _reader_fingerprint(definition) != current_reader['fingerprint']
                or not isinstance(claim, dict) or claim.get('publisher_role') != 'institution'
                or not isinstance(claim.get('institution_id'), str) or not claim['institution_id'].strip()
                or not isinstance(record.get('institution'), str) or not record['institution'].strip()
                or not isinstance(evidence, dict) or not evidence.get('sha256') or not evidence.get('archive_key')):
            invalid = True
            continue
        items.append({'record_key': record['record_key'], 'institution_id': claim['institution_id'],
            'name': record['institution'], 'detail_url': record.get('url'), 'scope': claim,
            'sha256': evidence['sha256'], 'archive_key': evidence['archive_key'], 'source_url': evidence.get('url')})
    return items, len(rows) > limit, invalid, rows[limit - 1]['page_key'] if limit and len(rows) >= limit else None


def _observation(db, directory, item):
    source, key = directory['source_id'], item['record_key']
    row = db.execute('''SELECT record.revision,record.payload,decision.payload AS decision FROM discovery_records record
        LEFT JOIN ingestion_directory_decisions decision ON decision.source_id=record.source_id
        AND decision.record_key=record.record_key AND decision.record_revision=record.revision
        WHERE record.source_id=? AND record.record_key=?''', (source, key)).fetchone()
    candidate, state, reason, reader, verified = None, 'missing_institution', 'directory_detail_not_admitted', None, False
    record = json.loads(row['payload']) if row is not None else {}
    evidence = record.get('listing_evidence', {})
    detail = evidence.get('directory_detail', {}).get('url', record.get('url'))
    if (row is not None and evidence.get('sha256') == item.get('sha256') and detail == item.get('detail_url')
            and record.get('authority_claim') == item.get('scope') and record.get('institution') == item.get('name')):
        decision = json.loads(row['decision']) if row['decision'] else {}
        candidate = decision.get('candidate_id')
        state, reason = 'pending_authority', decision.get('reason', 'directory_record_awaiting_admission')
        chain_current = bool(candidate and _authority_chain(db, candidate))
        verified = chain_current and _directory_identity_matches(
            db, candidate, item['name'], item['institution_id'], directory['registry_id'])
        if candidate and not verified:
            reason = 'publisher_identity_unresolved' if chain_current else 'authority_evidence_not_current'
            if chain_current:
                candidate = None
        if verified:
            reader = reader_status(db, candidate)
            if reader['state'] == 'enumeration_ready':
                state, reason = 'incomplete_enumeration', 'listing_coverage_not_proven'
            else:
                state, reason = 'missing_reader', reader['state']
    return {'record_key': key, 'institution_id': item['institution_id'], 'name': item['name'],
        'scope': item['scope'], 'detail_url': _display_url(item['detail_url']), 'target_id': directory['target_id'],
        'sha256': item['sha256'], 'archive_key': item['archive_key'], 'source_url': _display_url(item.get('source_url')),
        'candidate_id': candidate, 'identity_verified': verified,
        'deduplication_key': 'publisher:' + candidate if verified else None, 'state': state, 'reason': reason,
        'reader_state': reader['state'] if reader else None,
        'relationship_check_available': verified,
        'publisher_roles': {'institution': 'verified' if verified else 'missing' if state == 'missing_institution' else 'pending',
                            'gazette': 'unknown', 'organizer': 'unknown'}}




def _receipt(directories, observations, truncated, observations_truncated=False):
    # An unapproved registry entry cannot prove that two directory rows share an institution.
    unique = {}
    for item in observations:
        key = ('candidate', item['candidate_id']) if item.get('identity_verified') else ('row', item['target_id'], item['record_key'], item.get('institution_id'))
        evidence = {field: item.get(field) for field in ('target_id', 'record_key', 'source_url', 'sha256', 'archive_key')}
        if key not in unique:
            unique[key] = {**item, 'directory_evidence': [evidence]}
        elif evidence not in unique[key]['directory_evidence']:
            unique[key]['directory_evidence'].append(evidence)
    items = sorted(unique.values(), key=lambda item: (item['name'], item['target_id'], item['record_key']))
    counts = {state: sum(item['state'] == state for item in items) for state in
              ('missing_institution', 'pending_authority', 'missing_reader', 'incomplete_enumeration')}
    return {'directories': directories, 'institutions': items, 'observed_institutions': len(items),
            'expected_institutions': None, 'counts': counts, 'targets_truncated': truncated,
            'institutions_truncated': observations_truncated,
            'identity_unresolved': sum(not item.get('identity_verified') for item in items),
            'national_coverage_verified': False,
            'limitation': 'Observed directory claims only; unread partitions and unverified duplicate identities keep the full denominator unknown.'}
