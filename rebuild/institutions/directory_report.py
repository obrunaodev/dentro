"""Read source-specific institution families, omissions, evidence and historical status."""
from collections import Counter
from urllib.parse import urljoin
from rebuild.core.encoding import canonical, digest

CHECKS = '''SELECT check_id, outcome, issue, started_at, retrieved_at, revision, document_digest, policy_digest, metadata->>'url' AS source_url
 FROM public.dentro_iaia_directory_check WHERE scope_key=%s'''
CHECK_FIELDS = ('check_id','outcome','issue','started_at','retrieved_at','revision','document_digest','policy_digest','source_url')
# Two reports of the same acquisition time cannot prove recovery; only later evidence can.
ORDER = " ORDER BY retrieved_at DESC, (outcome='unresolved') DESC, check_id DESC"


def checks(conn, scope, observed=False, limit=1):
    query = CHECKS + (" AND outcome='observed'" if observed else '') + ORDER + ' LIMIT %s'
    return [dict(zip(CHECK_FIELDS,r)) for r in conn.execute(query, (scope,limit)).fetchall()]


def member_rows(conn, revision):
    fields = ('institution_id','native_id','name','source_group','families','seed_status','seed_snapshot')
    rows = conn.execute('''SELECT m.institution_id,m.native_id,m.name,m.source_group,m.families,s.discovery_status,s.last_snapshot
        FROM public.dentro_iaia_directory_member m LEFT JOIN public.dentro_iaia_institution s USING (institution_id)
        WHERE m.revision=%s ORDER BY m.institution_id''', (revision,)).fetchall()
    return [dict(zip(fields,r)) for r in rows]


def link_profiles(conn, policy, rows):
    # C1.2 already proved directory-to-profile membership. Both URL roles must match;
    # a profile on its own, a shared domain, or a similar name cannot link identities.
    proofs = {}
    for seed,status,revision,evidence,documents in conn.execute("""
          SELECT i.institution_id,i.discovery_status,i.last_snapshot,i.evidence,s.source_documents
          FROM public.dentro_iaia_institution i JOIN public.dentro_iaia_institution_snapshot s
          ON s.snapshot_digest=i.last_snapshot WHERE i.evidence->'locator' ? 'membership'
          AND EXISTS (SELECT 1 FROM jsonb_array_elements(s.source_documents) d
                      WHERE d->>'url'=%s)
          AND EXISTS (SELECT 1 FROM jsonb_array_elements(s.source_documents) d
                      WHERE d->>'source_key'=i.evidence->>'source_key' AND d->>'url'=ANY(%s))""",
          (policy['url'], [r['native_id'] for r in rows])).fetchall():
        urls = {doc['source_key']:doc['url'] for doc in documents}
        primary = urls[evidence['source_key']]
        for member in evidence['locator']['membership']:
            origin = urls[member['source_key']]
            selector = member['selector']
            if (origin == policy['url'] and selector['tag']=='a' and 'href' in selector['attrs']
                    and urljoin(origin, selector['attrs']['href']) == primary):
                proofs.setdefault(primary,{})[seed] = {'institution_id':seed,'status':status,
                    'seed_snapshot':revision,'basis':'directory_link_and_native_profile'}
    for row in rows:
        found = list(proofs.get(row['native_id'],{}).values())
        row['profile_seed_reference'] = found[0] if len(found) == 1 else None
        row['profile_reference_ambiguous'] = len(found) > 1


def absent_members(conn, scope, revision, policy_digest, limit):
    fields = ('institution_id','native_id','last_name','last_source_group','last_families','last_seen','last_seen_revision')
    rows = conn.execute('''WITH seen AS (
          SELECT revision,max(retrieved_at) AS at FROM public.dentro_iaia_directory_check
          WHERE scope_key=%s AND outcome='observed' AND policy_digest=%s GROUP BY revision)
        SELECT DISTINCT ON (m.institution_id) m.institution_id,m.native_id,m.name,m.source_group,m.families,s.at,m.revision
        FROM seen s JOIN public.dentro_iaia_directory_member m USING (revision)
        WHERE NOT EXISTS (SELECT 1 FROM public.dentro_iaia_directory_member cur WHERE cur.revision=%s AND cur.institution_id=m.institution_id)
        ORDER BY m.institution_id,s.at DESC LIMIT %s''', (scope,policy_digest,revision,limit+1)).fetchall()
    return [dict(zip(fields,r)) for r in rows[:limit]], len(rows) > limit


def comparison_seeds(conn, policy):
    results = {}
    for family,provider,native_id in policy['comparison_seeds']:
        row = conn.execute('''SELECT institution_id,name,discovery_status,provenance_kind,last_snapshot
            FROM public.dentro_iaia_institution WHERE provider=%s AND native_id=%s AND institution_type=%s''',
            (provider,native_id,family)).fetchone()
        if row:
            results.setdefault(family,[]).append(dict(zip(('institution_id','name','status','provenance','seed_snapshot'),row)))
    return results


def family_report(policy, rows, state, seeds):
    """Keep observed members, external bootstrap evidence and structural rules separate."""
    counts = Counter(f for row in rows for f in row['families'])
    output = {}
    for family in policy['compare']:
        uncertain_groups = policy.get('uncertain_subtypes', {}).get(family, [])
        possible = sum(1 for r in rows if family not in r['families']
                       and ('unclassified' in r['families'] or r['source_group'] in uncertain_groups))
        if counts[family]:
            last = 'observed_in_listing'
        elif possible:
            last = 'unresolved_classification'
        else:
            last = 'missing_from_listing'
        output[family] = {'status':last if state=='observed' else state,
                          'last_observed_status':last if rows else None,
                          'last_observed_count':counts[family] if rows else None,
                          'last_observed_unresolved_subtype_count':possible if rows else None,
                          'comparison_seeds':seeds.get(family,[])}
    for flag in ('unassessed','inapplicable'):
        for family,reason in policy[flag].items():
            output[family] = {'status':flag,'reason':reason}
    return output


def report(conn, requested_policy, members=False, history=0, omission_limit=100):
    """Return current status and last accepted evidence without promoting a failed check."""
    if (not isinstance(requested_policy,dict) or type(history) is not int or not 0 <= history <= 100
            or type(omission_limit) is not int or not 1 <= omission_limit <= 100):
        raise ValueError('A scope and bounded history count are required')
    scope = requested_policy['key']
    latest = checks(conn,scope,limit=max(1,history))
    good = checks(conn,scope,observed=True)
    policy, rows, removed, truncated = requested_policy, [], [], False
    if good:
        revision = good[0]['revision']
        policy = conn.execute('SELECT policy FROM public.dentro_iaia_directory_revision WHERE revision=%s',(revision,)).fetchone()[0]
        rows = member_rows(conn,revision)
        removed,truncated = absent_members(conn,scope,revision,good[0]['policy_digest'],omission_limit)
    state = latest[0]['outcome'] if latest else 'unchecked'
    if state == 'observed' and policy != requested_policy:
        state = 'policy_pending_recheck'
    result = {'scope_key': scope, 'scope':policy['scope'],'territory':policy['territory'],'provider':policy['provider'],
              'territory_kind':policy['territory_kind'],'requested_territory_kind':requested_policy['territory_kind'],
              'source_url':requested_policy['url'],'requested_scope':requested_policy['scope'],'state':state,'latest_attempt':latest[0] if latest else None,
              'last_observed':good[0] if good else None,'last_observed_members':len(rows) if good else None,
              'last_observed_groups':dict(sorted(Counter(r['source_group'] for r in rows).items())),
              'requested_policy_digest':digest(canonical(requested_policy)),
              'families':family_report(requested_policy, rows if policy == requested_policy else [], state,
                                       comparison_seeds(conn,requested_policy)),
              'absent_since_prior_observation':removed,'omissions_truncated':truncated,'omissions_limit':omission_limit}
    if policy != requested_policy:
        result['previous_policy_families'] = family_report(policy,rows,'historical',comparison_seeds(conn,policy))
    if members:
        link_profiles(conn,policy,rows)
        result['last_observed_rows'] = rows
    if history:
        result['latest_checks'] = latest
    return result
