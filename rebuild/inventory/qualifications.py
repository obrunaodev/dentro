"""Project exact issuer, page and event checks without reading document bodies."""
from psycopg.types.json import Jsonb
from rebuild.events.proof import validate as validate_event
from rebuild.events.store import authority as event_authority
from rebuild.institutions.source import canonical, digest
from rebuild.inventory.config import denominator
from rebuild.publishers.publisher import current_anchor


def exact_issue(conn, policy, directories, seeds):
    """Report one reviewed C2.1 act and its independent current directory anchor."""
    issuer, rel, reader = (policy[k] for k in ('institution', 'relationship', 'reader'))
    scope = directories[issuer['directory_scope_key']]
    item = {'kind': 'exact_issue', 'issuer_key': issuer['institution_id'], 'issuer': reader['issuing_authority'],
            'publisher_key': rel['publisher_key'], 'publisher_url': rel['publisher_url'], 'act_scope': rel['act_scope'],
            'act': reader['act_identifier'], 'publication_date': reader['publication_date'], 'source_url': reader['source_url'],
            'authority_state': 'candidate', 'reader_state': 'unqualified', 'continuous_range': None}
    if scope['state'] != 'observed' or issuer['institution_id'] not in seeds:
        return {**item, 'gap': 'Current reviewed directory and seed required'}
    try:
        revision = current_anchor(conn, policy)
    except ValueError as error:
        return {**item, 'gap': str(error)}
    # A newer overlapping review can supersede the prior policy for this issuer/publisher.
    rows = conn.execute('''SELECT relationship_id,reviewed_policy_digest,act_scope,authority_evidence_digest,
            effective_from,effective_until,created_at,publisher_url,directory_revision
        FROM public.dentro_iaia_publisher_relationship
        WHERE institution_id=%s AND publisher_key=%s AND directory_scope_key=%s AND directory_native_id=%s
          AND effective_from<=%s AND (effective_until IS NULL OR effective_until>=%s)
        ORDER BY created_at DESC,relationship_id DESC LIMIT 2''',
        (issuer['institution_id'], rel['publisher_key'], issuer['directory_scope_key'], issuer['directory_native_id'],
         reader['publication_date'], reader['publication_date'])).fetchall()
    if not rows or (len(rows) == 2 and rows[0][6] == rows[1][6]):
        return {**item, 'gap': 'No unambiguous latest relationship for the reviewed publication date'}
    relationship, stored_policy, act_scope, evidence, start, end, _, url, original_revision = rows[0]
    expected_key = digest(canonical({'policy_digest': stored_policy, 'directory_revision': original_revision}))
    if (relationship, stored_policy, act_scope, evidence, start.isoformat(), end.isoformat() if end else None, url) != (
            expected_key, digest(canonical(policy)), rel['act_scope'], reader['page_digest'], rel['effective_from'],
            rel['effective_until'], rel['publisher_url']):
        return {**item, 'gap': 'Latest overlapping publisher relationship differs from the reviewed policy'}
    item.update(authority_state='verified', relationship_id=relationship, effective_from=start, effective_until=end,
                current_directory_revision=revision)
    return _exact_page(conn, item, reader)


def _exact_page(conn, item, reader):
    rows = conn.execute('''SELECT qualification_id,section,page,page_digest,checked_at,issuing_authority,act_date,
            evidence->>'source_url' FROM public.dentro_iaia_reader_qualification
        WHERE relationship_id=%s AND act_identifier=%s AND publication_date=%s
        ORDER BY checked_at DESC,qualification_id DESC LIMIT 2''',
        (item['relationship_id'], reader['act_identifier'], reader['publication_date'])).fetchall()
    if not rows or (len(rows) == 2 and rows[0][4] == rows[1][4]):
        return {**item, 'gap': 'No unambiguous latest exact-page observation'}
    qid, section, page, sha, checked, issuer, act_date, url = rows[0]
    expected_key = digest(canonical({'relationship_id': item['relationship_id'], 'reader': reader}))
    if (qid, section, page, sha, issuer, act_date.isoformat(), url) != (
            expected_key, reader['section'], reader['page'], reader['page_digest'], reader['issuing_authority'], reader['act_date'], reader['source_url']):
        return {**item, 'gap': 'Latest exact-page observation differs from the reviewed source'}
    return {**item, 'reader_state': 'verified', 'qualification_id': qid, 'section': section, 'page': page,
            'page_digest': sha, 'checked_at': checked}


def _municipal_anchor(spec, seeds, directories, members):
    seed = seeds.get(spec['institution_id'])
    if not seed or (seed['name'], seed['provider'], seed['native_id']) != (
            spec['name'], spec['directory_provider'], spec['directory_native_id']):
        return 'Reviewed institutional seed is absent or changed'
    anchor = spec['directory_membership']
    if anchor is None:
        if seed['provenance_kind'] != 'first_party_self_description' or seed['name'] != spec['issuer_name']:
            return 'The seed alone does not identify this issuer'
        return None
    scope = directories.get(anchor['scope_key'])
    row = members.get((anchor['scope_key'], anchor['institution_id']))
    fields = ('native_id', 'name', 'source_group', 'families')
    if (not scope or scope['state'] != 'observed' or not row or row['name'] != spec['issuer_name']
            or any(row[k] != anchor[k] for k in fields)):
        return 'Reviewed issuer is absent from the current directory or its classification changed'
    return None


def _municipal_act(conn, publisher, spec, act, policy_digest):
    # Filtering by digest first could resurrect an older proof after a new source or policy.
    rows = conn.execute('''SELECT observation_id,reviewed_policy_digest,source_digest,issuing_authority,edition_id,
            source_url,checked_at,act_date FROM public.dentro_iaia_municipal_act_reader
        WHERE institution_id=%s AND publisher_key=%s AND act_identifier=%s AND publication_date=%s
        ORDER BY checked_at DESC,observation_id DESC LIMIT 2''',
        (spec['institution_id'], publisher['publisher_key'], spec['act_identifier'], spec['publication_date'])).fetchall()
    if not rows or (len(rows) == 2 and rows[0][6] == rows[1][6]):
        return None
    obs_id, stored_policy, source_digest, issuer, edition, url, checked, act_date = rows[0]
    expected_id = digest(canonical({'policy_digest': policy_digest, 'institution_id': spec['institution_id'],
                                    'act': int(act), 'source_digest': source_digest}))
    expected_url = f"{publisher['api_url']}/edicoes/atos/{act}/publicado"
    if (expected_id, policy_digest, spec['issuer_name'], spec['edition_id'], expected_url, spec['act_date']) != (
            obs_id, stored_policy, issuer, edition, url, act_date.isoformat()):
        return None
    return {'observation_id': obs_id, 'source_digest': source_digest, 'source_url': url, 'checked_at': checked}


def municipal_issues(conn, policy, directories, seeds, members):
    """Evaluate each configured issuer and act separately, binding each page to its current act source."""
    publisher, policy_digest = policy['publisher'], digest(canonical(policy))
    expected = set()
    for spec in publisher['observed_institutions']:
        anchor = spec['directory_membership']
        issuer = anchor['institution_id'] if anchor else spec['institution_id']
        for act in spec['acts']:
            if (issuer, act) in expected or not isinstance(act, str) or not act.isdecimal():
                raise ValueError('Distinct configured municipal issuer/act pairs required')
            expected.add((issuer, act))
            item = {'kind': 'municipal_issue', 'issuer_key': issuer, 'act_seed_key': spec['institution_id'],
                    'issuer': spec['issuer_name'], 'act_scope': spec['act_scope'], 'publisher_key': publisher['publisher_key'],
                    'publisher_url': publisher['publisher_url'], 'act_id': act, 'act': spec['act_identifier'],
                    'publication_date': spec['publication_date'], 'edition': spec['edition_id'],
                    'authority_state': 'candidate', 'reader_state': 'unqualified', 'continuous_range': None}
            gap = _municipal_anchor(spec, seeds, directories, members)
            observation = _municipal_act(conn, publisher, spec, act, policy_digest)
            if gap or observation is None:
                yield {**item, 'gap': gap or 'Latest act missing, ambiguous or under a different source/policy'}
                continue
            row = conn.execute('''SELECT proof_id,page_number,page_digest,edition_pdf_digest,evidence->'receipt'->'source_urls'
                FROM public.dentro_iaia_municipal_page_proof
                WHERE observation_id=%s AND reviewed_policy_digest=%s AND source_digest=%s AND institution_id=%s
                  AND act_identifier=%s AND issuing_authority=%s AND publication_date=%s AND edition_id=%s''',
                (observation['observation_id'], policy_digest, observation['source_digest'], spec['institution_id'],
                 spec['act_identifier'], spec['issuer_name'], spec['publication_date'], spec['edition_id'])).fetchone()
            item.update(observation, authority_state='verified')
            if row:
                material = {'observation_id': observation['observation_id'], 'policy_digest': policy_digest,
                            'edition_pdf_digest': row[3], 'page_digest': row[2], 'page': row[1]}
                # Migration 0022 bound existing proofs to their act source without rekeying them.
                # The SQL predicate above requires that binding for both generations of proof IDs.
                keys = (digest(canonical(material)), digest(canonical({**material, 'source_digest': observation['source_digest']})))
                if row[0] in keys:
                    item.update(zip(('proof_id', 'page', 'page_digest', 'edition_digest', 'issue_source_urls'), row), reader_state='verified')
            if item['reader_state'] != 'verified':
                item['gap'] = 'Current act has no exact issue page bound to its source digest'
            yield item


def event_check(conn, policy, publisher_policies):
    """Read only the latest route check and verify its current policy, authority and retained origin keys."""
    validate_event(policy)
    key = policy['route_key']
    row = conn.execute('''SELECT check_id,policy_digest,state,checked_at,
            CASE WHEN octet_length(result::text)<=131072 THEN result END,policy=%s
        FROM public.dentro_iaia_event_route_check WHERE route_key=%s ORDER BY check_sequence DESC LIMIT 1''',
        (Jsonb(policy), key)).fetchone()
    item = {'route_key': key, 'state': 'unqualified', 'expected_origins': len(policy['documents']),
            'issuer_key': policy['publisher_policy']['institution']['institution_id'],
            'active_admission': False, 'continuous_range': None}
    if not row:
        return {**item, 'gap': 'No stored check'}
    check_id, stored_policy, state, checked, result, same_policy = row
    item.update(check_id=check_id, checked_at=checked, latest_stored_state=state)
    if not same_policy or stored_policy != digest(canonical(policy)) or policy['publisher_policy'] not in publisher_policies:
        return {**item, 'state': 'withheld', 'gap': 'Event policy or prerequisite publisher qualification is no longer current'}
    if not result or check_id != digest(canonical([stored_policy, result])) or result['state'] != state:
        return {**item, 'state': 'withheld', 'gap': 'Stored result fails its immutable check identity or size bound'}
    try:
        event_authority(conn, policy, result)
    except ValueError as error:
        return {**item, 'state': 'withheld', 'gap': str(error)}
    edges = conn.execute('''SELECT s.source_key,s.document_digest,s.observation=c.result->'observations'->s.source_key
        FROM public.dentro_iaia_event_route_source s JOIN public.dentro_iaia_event_route_check c USING(check_id)
        WHERE s.check_id=%s ORDER BY s.source_key LIMIT 17''', (check_id,)).fetchall()
    origins = {k: sha for k, sha, _ in edges}
    observed = {k: o['sha256'] for k, o in result['observations'].items()}
    if (not all(match for _, _, match in edges) or origins != observed or not origins.keys() <= policy['documents'].keys()
            or (state == 'qualified' and origins.keys() != policy['documents'].keys())):
        return {**item, 'state': 'withheld', 'gap': 'Current retained origins differ from the checked source graph'}
    item.update(state=state, source_observations=denominator(len(policy['documents']), len(origins)), gaps=result['gaps'])
    if state != 'qualified':
        return item
    item.update({k: result[k] for k in ('qualification_kind', 'lifecycle', 'reader_limits', 'act_correspondence')})
    item['origins'] = {k: {'url': result['observations'][k]['url'], 'sha256': v} for k, v in sorted(origins.items())}
    item['authority_edges'] = [{k: e[k] for k in ('from', 'to', 'kind', 'cross_domain')} for e in result['edges']]
    if 'javascript_attachment' in result:
        js = result['javascript_attachment']
        item['script_reader'] = {k: js[k] for k in ('method', 'javascript_executed', 'browser_rendered',
                                                    'initial_html_anchor_count', 'attachment')}
        item['script_reader']['listed_attachments'] = denominator(js['listed_attachment_count'], js['qualified_attachment_count'])
    return item
