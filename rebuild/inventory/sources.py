"""Read current C1 evidence by source identity and retain failed-check distinctions."""
from collections import Counter
import sys
from rebuild.inventory.config import REBUILD, denominator, read_config
from rebuild.institutions.source import canonical, digest

# C1's existing command modules use sibling imports.
sys.path.insert(0, str(REBUILD / 'institutions'))
from directory_capture import policies
from directory_html import identity
from directory_report import checks, comparison_seeds, family_report, link_profiles, member_rows

SEED_FIELDS = ('institution_id', 'provider', 'native_id', 'name', 'government_level', 'power', 'institution_type',
               'jurisdiction_id', 'jurisdiction_basis', 'administration', 'autonomy', 'provenance_kind',
               'discovery_status', 'last_snapshot', 'source_url')


def seeds(conn):
    """Compare stored bootstrap identities to the reviewed, bounded C1.2 registry."""
    registry = read_config(REBUILD / 'institutions/seeds.json')
    expected = {identity(r['provider'], r['native_id']) for r in registry['records']}
    last = conn.execute('''SELECT c.check_id,c.last_retrieved_at,c.snapshot_digest,s.registry
        FROM public.dentro_iaia_institution_check c JOIN public.dentro_iaia_institution_snapshot s USING(snapshot_digest)
        ORDER BY c.last_retrieved_at DESC,c.check_id DESC LIMIT 1''').fetchone()
    current = bool(last and last[3] == registry)
    data = conn.execute('''SELECT i.institution_id,i.provider,i.native_id,i.name,i.government_level,i.power,i.institution_type,
        i.jurisdiction_id,i.jurisdiction_basis,i.administration,i.autonomy,i.provenance_kind,i.discovery_status,i.last_snapshot,
        (SELECT d->>'url' FROM jsonb_array_elements(s.source_documents) d WHERE d->>'source_key'=i.evidence->>'source_key')
        FROM public.dentro_iaia_institution i JOIN public.dentro_iaia_institution_snapshot s ON i.last_snapshot=s.snapshot_digest
        ORDER BY i.institution_id LIMIT 1001''').fetchall()
    if len(data) > 1000:
        raise ValueError('Stored seed cohort exceeds the C1.2 importer bound')
    rows = [dict(zip(SEED_FIELDS, r)) for r in data]
    for row in rows:
        row['current'] = current and row['institution_id'] in expected
    observed = sum(r['current'] for r in rows)
    return {'configured_seed_ids': denominator(len(expected), observed), 'stored_rows': len(rows),
            'latest_check_id': last[0] if last else None, 'retrieved_at': last[1] if last else None,
            'snapshot': last[2] if last else None, 'policy_current': current}, rows


def _directory(conn, policy):
    scope = policy['key']
    latest, last_good = checks(conn, scope), checks(conn, scope, observed=True)
    last = latest[0] if latest else None
    good = last_good[0] if last_good else None
    state = last['outcome'] if last else 'unchecked'
    rows, historical_count = [], None
    if good:
        revision = good['revision']
        historical_count = conn.execute('SELECT count(*) FROM public.dentro_iaia_directory_member WHERE revision=%s',
                                        (revision,)).fetchone()[0]
        if historical_count > 2000:
            raise ValueError('Stored roster exceeds the C1.3 importer bound')
        if state == 'observed':
            stored = conn.execute('SELECT policy FROM public.dentro_iaia_directory_revision WHERE revision=%s', (revision,)).fetchone()
            if not stored or stored[0] != policy or last['policy_digest'] != digest(canonical(policy)):
                state = 'policy_pending_recheck'
            else:
                rows = member_rows(conn, revision)
                fields = ('institution_id', 'native_id', 'name', 'source_group', 'families')
                material = [{k: row[k] for k in fields} for row in rows]
                if digest(canonical({'policy': policy, 'rows': material})) != revision:
                    state, rows = 'roster_revision_mismatch', []
                else:
                    link_profiles(conn, policy, rows)
    families = family_report(policy, rows, state, comparison_seeds(conn, policy))
    record = {'key': scope, 'territory': policy['territory'], 'territory_kind': policy['territory_kind'],
              'scope': policy['scope'], 'source_url': policy['url'], 'provider': policy['provider'], 'state': state,
              'latest_check': last, 'last_observed_check': good, 'last_observed_row_count': historical_count,
              'current_memberships': len(rows), 'territorial_institution_total': None, 'families': families}
    return record, rows


def directories(conn):
    """Read all configured scopes without promoting historical membership after a failed check."""
    details, memberships = {}, []
    for key, policy in sorted(policies().items()):
        report, rows = _directory(conn, policy)
        details[key] = report
        for row in rows:
            memberships.append({**row, 'scope_key': key, 'territory': policy['territory'], 'provider': policy['provider']})
    return details, memberships


def geography_summary(conn):
    """Compare actual territorial counts with the most recent independently imported IBGE snapshot."""
    check = conn.execute('''SELECT c.check_id,c.snapshot_digest,c.last_retrieved_at,s.counts
        FROM public.dentro_iaia_geography_check c JOIN public.dentro_iaia_geography_snapshot s USING(snapshot_digest)
        ORDER BY c.last_retrieved_at DESC,c.check_id DESC LIMIT 1''').fetchone()
    counts = conn.execute('SELECT level,kind,count(*) FROM public.dentro_iaia_geography GROUP BY level,kind').fetchall()
    levels, kinds = Counter(), {}
    for level, kind, count in counts:
        levels[level] += count
        kinds[kind] = count
    if not check or dict(levels) != check[3]:
        raise ValueError('Stored geography counts differ from the latest IBGE snapshot')
    return {'snapshot': check[1], 'check_id': check[0], 'retrieved_at': check[2], 'kinds': kinds,
            'levels': {k: denominator(check[3][k], n) for k, n in sorted(levels.items())},
            'territories': denominator(sum(check[3].values()), sum(levels.values()))}


def geography_rows(conn, page_size):
    """Stream every territory using the unique (level, IBGE code) index and an exclusive cursor."""
    if type(page_size) is not int or not 1 <= page_size <= 200:
        raise ValueError('Page size must be between 1 and 200')
    fields = ('geography_id', 'ibge_code', 'name', 'abbreviation', 'kind', 'parent_id')
    for level in ('region', 'uf', 'locality'):
        after = ''
        while True:
            page = conn.execute('''SELECT geography_id,ibge_code,name,abbreviation,kind,parent_id
                 FROM public.dentro_iaia_geography WHERE level=%s AND ibge_code>%s
                 ORDER BY ibge_code LIMIT %s''', (level, after, page_size)).fetchall()
            for row in page:
                yield {'level': level, **dict(zip(fields, row))}
            if len(page) < page_size:
                break
            after = page[-1][1]
