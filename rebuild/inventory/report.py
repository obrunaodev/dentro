"""National source inventory and pilot qualification from one iaia snapshot."""
from collections import Counter, defaultdict
from rebuild.events.authorization_store import current_check as authorization_check
from rebuild.inventory.config import REBUILD, denominator, policy_file, read_config, settings
from rebuild.inventory.qualifications import event_check, exact_issue, municipal_issues
from rebuild.inventory.sources import directories, geography_rows, geography_summary, seeds
from rebuild.institutions.sync import boundary


def _source_evidence(conn, cohorts, scopes, seed_rows, member_rows):
    current = {r['institution_id']: r for r in seed_rows if r['current']}
    members = {(r['scope_key'], r['institution_id']): r for r in member_rows}
    issues, events = [], []
    for key, cohort in cohorts.items():
        prerequisites = []
        for name in cohort['exact_issue_policies']:
            policy = policy_file('publishers', name)
            result = exact_issue(conn, policy, scopes, current)
            issues.append({'cohort': key, **result})
            if result['reader_state'] == 'verified':
                prerequisites.append(policy)
        for name in cohort['municipal_policies']:
            policy = policy_file('publishers', name)
            issues.extend({'cohort': key, **r} for r in municipal_issues(conn, policy, scopes, current, members))
        for name in cohort['event_policies']:
            events.append({'cohort': key, **event_check(conn, policy_file('events', name), prerequisites)})
    return issues, events


def _authorization_examples(conn, cohorts):
    rows = []
    for cohort, config in cohorts.items():
        for name in config['authorization_policies']:
            policy = policy_file('events', name)
            result = authorization_check(conn, policy)
            rows.append({'cohort': cohort, 'route_key': policy['route_key'], **result})
    return rows


def _authorization_gate(examples):
    # The criterion asks for one evidenced example, regardless of how many routes were tried.
    qualified = set()
    for row in examples:
        if (row['state'] != 'qualified' or row.get('qualification_kind') != 'authorization_without_banca'
                or row.get('active_admission') is not False):
            continue
        facts = row['authorization']
        if (facts['banca_at_issuance'] == 'not_named_in_act'
                and facts['external_banca_in_reviewed_sources'] == 'no_designation_evidenced'):
            qualified.add(row['route_key'])
    attempted = any(r.get('check_id') for r in examples)
    return {'state': 'verified' if qualified else 'unresolved' if attempted else 'untested',
            'required_route_example': denominator(1, int(bool(qualified))), 'verified_route_keys': sorted(qualified)}


def _label_sources(scopes, seed_rows, member_rows, issues):
    verified = {i['issuer_key'] for i in issues if i['authority_state'] == 'verified'}
    for row in seed_rows:
        row['publisher_issuer_key'] = row['institution_id'] if row['current'] and row['institution_id'] in verified else None
        row['state'] = 'verified' if row['publisher_issuer_key'] else 'candidate'
        if not row['current']:
            row['state'] = 'unknown_inventory'
    for row in member_rows:
        ref = row['profile_seed_reference']
        key = row['institution_id']
        if key not in verified and ref:
            key = ref['institution_id']
        row['publisher_issuer_key'] = key if key in verified else None
        row['state'] = 'verified' if row['publisher_issuer_key'] else 'candidate'
    family_states = {'observed_in_listing': 'candidate', 'missing_from_listing': 'missing', 'inapplicable': 'inapplicable'}
    for scope in scopes.values():
        for family in scope['families'].values():
            family['inventory_state'] = family_states.get(family['status'], 'unknown_inventory')


def _source_counts(seed_rows, member_rows):
    valid_seeds = [s for s in seed_rows if s['current']]
    ids = {r['institution_id'] for r in [*valid_seeds, *member_rows]}
    owners = {r['publisher_issuer_key'] for r in [*valid_seeds, *member_rows] if r['publisher_issuer_key']}
    verified_ids = {r['institution_id'] for r in [*valid_seeds, *member_rows] if r['publisher_issuer_key']}
    return {'publisher_proof_for_observed_keys': denominator(len(ids), len(verified_ids)),
            'current_seed_rows': len(valid_seeds), 'current_directory_memberships': len(member_rows),
            'observed_provider_keys': denominator(None, len(ids)), 'verified_publication_issuer_keys': len(owners),
            'state': 'unknown_inventory'}


def _type_counts(seed_rows, member_rows):
    counts = defaultdict(lambda: {'seed_rows': Counter(), 'directory_memberships': Counter()})
    for row in seed_rows:
        counts[row['institution_type']]['seed_rows'][row['state']] += 1
    for row in member_rows:
        for family in row['families']:
            counts[family]['directory_memberships'][row['state']] += 1
    return dict(sorted(counts.items()))


def _pilot(cohort_key, cohort, manifest, scopes, seed_rows, member_rows, issues, events):
    level, territory = cohort['government_level'], cohort['jurisdiction']
    scope_keys = cohort['directories']
    kind = {'federal': 'federal', 'state': 'state', 'municipal': 'municipality'}[level]
    if any((scopes[k]['territory'], scopes[k]['territory_kind']) != (territory, kind) for k in scope_keys):
        raise ValueError('Directory scope differs from configured ownership or jurisdiction')
    members = [r for r in member_rows if r['scope_key'] in scope_keys]
    ids = {r['institution_id'] for r in members}
    selected = [s for s in seed_rows if s['current'] and s['government_level'] == level and
                (level == 'federal' or s['jurisdiction_id'] == territory or s['institution_id'] in ids)]
    unlocated = [s for s in seed_rows if s['current'] and s['government_level'] == level and level != 'federal'
                 and s['jurisdiction_id'] is None and s['institution_id'] not in ids]
    acts = [i for i in issues if i['cohort'] == cohort_key]
    routes = [r for r in events if r['cohort'] == cohort_key]
    roots = [r for r in manifest['roots'] if r['scope'] in cohort['root_scopes'] and r['kind'].startswith('publication_')]
    blocked = manifest['blocked_publication_candidate']
    return {'cohort': cohort_key, 'ownership': level, 'jurisdiction': territory, 'required_workplace_ufs': cohort['workplace_ufs'],
            'directory_scopes': scope_keys, 'current_directory_checks': denominator(len(scope_keys), sum(scopes[k]['state'] == 'observed' for k in scope_keys)),
            'supplemental_scopes_with_mixed_ownership': cohort['supplemental_directories'],
            'source_inventory': _source_counts(selected, members), 'unassigned_seed_ids_with_this_ownership': [s['institution_id'] for s in unlocated],
            'configured_publisher_acts': denominator(len(acts), sum(i['authority_state'] == 'verified' for i in acts)),
            'configured_exact_issue_pages': denominator(len(acts), sum(i['reader_state'] == 'verified' for i in acts)),
            'configured_event_checks': denominator(len(routes), sum(r['state'] == 'qualified' for r in routes)),
            'publication_roots_at_freeze': [{'url': r['url'], 'observation': r['qualification']} for r in roots],
            'blocked_publication_root_at_freeze': blocked if blocked['scope'] in cohort['root_scopes'] else None,
            'subsequent_access_receipts': [policy_file('publishers', name) for name in cohort['access_receipts']],
            'complete_blind_week': denominator(1, 0), 'complete_four_year_window': denominator(1, 0),
            'admitted_concursos': None, 'workplace_evidence': 'unassessed', 'missed_items': None,
            'unrelated_downloads': None, 'unrelated_download_bytes': None}


def _territory_context(conn, scopes, seed_rows, member_rows):
    grouped_seeds, grouped_members, directory_keys = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in seed_rows:
        if row['jurisdiction_id']:
            grouped_seeds[row['jurisdiction_id']].append(row)
    for row in member_rows:
        if row['territory']:
            grouped_members[row['territory']].append(row)
    for scope in scopes.values():
        if scope['territory']:
            directory_keys[scope['territory']].append(scope['key'])
    buckets = {}
    keys = sorted(grouped_seeds.keys() | grouped_members.keys() | directory_keys.keys())
    kinds = dict(conn.execute('SELECT geography_id,kind FROM public.dentro_iaia_geography WHERE geography_id=ANY(%s)', (keys,)))
    owner_by_kind = {'state': 'state', 'federal_district': 'federal_district', 'municipality': 'municipal'}
    for geo in keys:
        seeds_here, members_here = grouped_seeds[geo], grouped_members[geo]
        owner = owner_by_kind.get(kinds[geo])
        jurisdiction_only = [s for s in seeds_here if s['government_level'] != owner]
        owner_seeds = [s for s in seeds_here if s['government_level'] == owner]
        buckets[geo] = {'other_ownership_jurisdiction_seeds': [s['institution_id'] for s in jurisdiction_only],
                        'jurisdiction_seed_rows_by_ownership': dict(Counter(r['government_level'] for r in seeds_here if r['current'])),
                        'institution_types': _type_counts(owner_seeds, members_here),
                        'source_inventory': _source_counts(owner_seeds, members_here), 'directory_scopes': directory_keys[geo]}
    return buckets


def _summary(conn, cohorts, manifest, scopes, seed_summary, seed_rows, member_rows, issues, events):
    geo = geography_summary(conn)
    current_territories = sorted({s['territory'] for s in scopes.values() if s['territory'] and s['state'] == 'observed'})
    observed = Counter(kind for (kind,) in conn.execute(
        'SELECT kind FROM public.dentro_iaia_geography WHERE geography_id=ANY(%s)', (current_territories,)))
    geo['with_any_current_scoped_directory'] = {
        'uf': denominator(geo['levels']['uf']['expected'], observed['state'] + observed['federal_district']),
        'municipality': denominator(geo['kinds']['municipality'], observed['municipality'])}
    pilots = [_pilot(k, c, manifest, scopes, seed_rows, member_rows, issues, events) for k, c in cohorts.items()]
    selected = {g for c in cohorts.values() for g in [c['jurisdiction'], *c['workplace_ufs']] if g}
    kinds = dict(conn.execute('SELECT geography_id,kind FROM public.dentro_iaia_geography WHERE geography_id=ANY(%s)', (sorted(selected),)))
    if any(kinds.get(g) not in ('state', 'federal_district') for c in cohorts.values() for g in c['workplace_ufs']):
        raise ValueError('A configured workplace UF is unavailable')
    if any(kinds.get(c['jurisdiction']) != {'state': 'state', 'municipal': 'municipality'}[c['government_level']]
           for c in cohorts.values() if c['jurisdiction']):
        raise ValueError('A configured owner jurisdiction is unavailable')
    window = ('timezone', 'start_inclusive', 'end_exclusive')
    return {'format_version': 2, 'database_snapshot_at': conn.execute('SELECT transaction_timestamp()').fetchone()[0].isoformat(), 'national_geography': geo, 'seed_cohort': seed_summary,
            'source_inventory': _source_counts(seed_rows, member_rows),
            'configured_directory_checks': denominator(len(scopes), sum(s['state'] == 'observed' for s in scopes.values())),
            'institution_types': _type_counts(seed_rows, member_rows), 'pilots': pilots,
            'blind_week': {k: manifest['publication_window'][k] for k in window},
            'historical_search': {k: manifest['initial_search_policy'][k] for k in ('start_inclusive', 'end_exclusive')},
            'historical_blind_acquisition': read_config(REBUILD / 'inventory/historical_blind_receipt.json'),
            'evaluation': 'The sealed historical acquisition measured 29/38 publications and nine misses. Current complete-cohort coverage remains unqualified; total unrelated downloads and bytes remain unknown. Post-blind regressions do not revise that measurement.',
            'period_qualification': 'Exact issues and historical event attachments do not establish a complete cohort window.',
            'inapplicability_bases': read_config(REBUILD / 'inventory/territorial_rules.json'),
            'counting': 'Source keys use provider and native identity. Multi-family rows count once in each family. National employer total unknown.'}


def snapshot_records(conn, mode, page_size):
    """Produce summary and optional source/territory detail inside the caller's single snapshot."""
    if mode not in ('summary', 'report') or type(page_size) is not int or not 1 <= page_size <= 200:
        raise ValueError('Expected summary or report and page size 1..200')
    cohorts, manifest = settings()
    seed_info, seed_rows = seeds(conn)
    scopes, members = directories(conn)
    issues, events = _source_evidence(conn, cohorts, scopes, seed_rows, members)
    _label_sources(scopes, seed_rows, members, issues)
    summary = _summary(conn, cohorts, manifest, scopes, seed_info, seed_rows, members, issues, events)
    examples = _authorization_examples(conn, cohorts)
    summary['authorization_without_banca'] = _authorization_gate(examples)
    yield {'record': 'summary', **summary}
    if mode == 'summary':
        return
    for kind, rows in [('directory', scopes.values()), ('seed', seed_rows), ('membership', members),
                       ('publisher_act', issues), ('event_check', events), ('authorization_check', examples)]:
        for row in rows:
            yield {'record': kind, **row}
    context = _territory_context(conn, scopes, seed_rows, members)
    scoped = sorted({s['territory'] for s in scopes.values() if s['territory'] and s['state'] == 'observed'})
    children = conn.execute("""SELECT parent_id,count(*),count(*) FILTER (WHERE kind='municipality'),
            count(*) FILTER (WHERE kind='municipality' AND geography_id=ANY(%s))
        FROM public.dentro_iaia_geography WHERE level='locality' GROUP BY parent_id""", (scoped,))
    child_counts = {parent: (total, municipalities, checked) for parent, total, municipalities, checked in children}
    empty = {'source_inventory': _source_counts([], []), 'institution_types': {}, 'directory_scopes': [],
             'jurisdiction_seed_rows_by_ownership': {}, 'other_ownership_jurisdiction_seeds': []}
    levels = Counter()
    for geo in geography_rows(conn, page_size):
        levels[geo['level']] += 1
        row = {'record': 'territory', 'institution_inventory_state': 'unknown_inventory', **geo, **context.get(geo['geography_id'], empty)}
        if geo['level'] == 'uf':
            total, municipalities, checked = child_counts[geo['geography_id']]
            row['statistical_localities'] = total
            row['municipalities_with_any_current_scoped_directory'] = denominator(municipalities, checked)
        if geo['level'] == 'locality':
            row['inapplicable'] = [rule for rule, basis in summary['inapplicability_bases'].items() if geo['kind'] in basis['kinds']]
        yield row
    if any(levels[k] != v['observed'] for k, v in summary['national_geography']['levels'].items()):
        raise ValueError('Streamed geography count differs from the snapshot')
    yield {'record': 'end', 'territories_emitted': sum(levels.values()), 'levels': levels}


def records(conn, mode='report', page_size=200):
    """Read the complete export under one read-only, repeatable PostgreSQL snapshot."""
    boundary(conn)
    with conn.transaction():
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        yield from snapshot_records(conn, mode, page_size)
