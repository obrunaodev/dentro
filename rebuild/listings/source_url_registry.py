"""Retain official route observations and enqueue shared coverage gaps."""
from psycopg.types.json import Jsonb

from rebuild.blind.handoff_trust import scope_for
from rebuild.core.encoding import canonical, digest
from rebuild.core.urls import source_url
from rebuild.listings.date_range import _bounded_json
from rebuild.listings.range_store import previous
from rebuild.listings.scope_policy import applicable


KINDS = ('diario', 'orgao', 'banca')


def scopes_for(root, policy):
    """Expand reviewed geographic and branch bindings into public demand keys."""
    scopes = {':'.join((location['level'], power, location.get('uf','-'), location.get('city','-')))
              for location in policy['scope_bindings'].get(root['scope'], ())
              for power in policy['branch_bindings'].get(root['branch'], ())}
    return sorted(filter(applicable, scopes))


def _beneficiary_scope(beneficiary):
    level, power = beneficiary['level'], beneficiary['power']
    uf, city = beneficiary['jurisdiction_uf'], beneficiary['jurisdiction_city']
    if (not power or level == 'state' and not uf or level == 'municipal' and not city
            or level not in ('federal','state','municipal')):
        return None
    scope = ':'.join((level,power,uf or '-',city or '-'))
    return scope if applicable(scope) else None


def _record(connection, scopes, kind, key, day, url, evidence):
    source_url(url)
    scopes = [scope for scope in scopes if applicable(scope)]
    if not scopes:
        return
    checksum = digest(canonical(evidence))
    with connection.transaction():
        connection.execute('SELECT pg_advisory_xact_lock(1313093)')
        if kind == 'diario' and scopes:
            connection.execute('INSERT INTO public.dentro_iaia_official_publisher (url) VALUES (%s)'
                               ' ON CONFLICT DO NOTHING',(url,))
        for scope in scopes:
            connection.execute('''INSERT INTO public.dentro_iaia_official_source_history
                (scope,kind,route_key,evidence_sha256,observed_on,url,evidence)
                VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (scope,kind,key,checksum,day,url,Jsonb(evidence)))
            connection.execute('''UPDATE public.dentro_iaia_official_source_discovery SET state='verified'
                WHERE scope=%s AND kind=%s AND state='pending' ''', (scope,kind))


def record_banca_binding(connection, scope, day, contest, checksum, referral, *, opening_executor=None):
    """Retain a verified organizer route against its exact signed opening."""
    event = referral['candidate']
    proof = {'contest_id': contest, 'opening_url': referral['edital_url'], 'opening_sha256': checksum,
             'official_chain': referral['official_chain'],
             'organizer_evidence_sha256': referral.get('candidate_sha256') or referral['edital_sha256']}
    if opening_executor is not None:
        proof['opening_executor'] = opening_executor
    _record(connection, [scope], 'banca', contest + ':' + digest(event.encode()), day, event, proof)


def record_checkpoint(connection, registry, target, run_id, day):
    """Record a reviewed root only after its exact reader checkpoint verifies it."""
    root, url, profile = (target[k] for k in ('root','url','profile'))
    if profile.get('protocol') in ('amm-mg-gazette', 'jmg-municipal-print'):
        from rebuild.listings import amm_mg_issuer_coverage, jmg_municipal_coverage

        saved = previous(connection, run_id, root['id'], day)
        if saved is not None and saved[0] == 2 and saved[3]['state'] == 'blocked':
            saved = previous(connection, run_id, root['id'], day, attempt=1)
        reader = amm_mg_issuer_coverage if profile['protocol'] == 'amm-mg-gazette' else jmg_municipal_coverage
        return reader.register_checkpoint(connection, day, target, saved)
    policy = _bounded_json(registry)
    if (root | {'url':url}) not in policy['roots']:
        return
    saved = previous(connection,run_id,root['id'],day)
    if saved is None:
        return
    attempt, expected, checksum, payload = saved
    if (expected != digest(canonical([root,url,profile,day.isoformat()]))
            or payload['root'] != root or payload['root_url'] != url
            or payload['adapter'] != profile['adapter']
            or payload['state'] not in ('checked','empty')):
        return
    if not any(row.get('url') == url and row.get('status') == 200 and row.get('sha256')
               for row in payload.get('requests',())):
        return
    state_reader = profile.get('protocol') in ('acre-diary-month', 'rr-diary-month', 'tocantins-diary-search')
    if state_reader and not any(row.get('date') == day.isoformat() and row.get('edition_sha256')
                              for row in payload.get('editions', ())):
        return
    kind = 'diario' if state_reader or profile['adapter'] in ('dou','dom','mg-jornal','sinj') else 'orgao'
    if kind == 'orgao' and root['kind'] not in ('institution_portal','institution_directory_portal'):
        return
    proof = {'checkpoint':checksum, 'run_id':run_id, 'attempt':attempt,
             'target':{k:target[k] for k in ('root','url','profile')}}
    _record(connection,scopes_for(root,policy),kind,root['id'],day,url,proof)
    return True


def record_event(connection, registry, root, day, handoff_policy, delivery, artifact_id):
    """Record event routes only from the exact signed opening resolver."""
    scopes = scopes_for(root,_bounded_json(registry))
    for outcome in delivery.get('attempts',()):
        if not (outcome['status'] == 'published'
                or outcome['status'] == 'resolved' and outcome.get('opening_identity')):
            continue
        url = outcome['event_url']
        kind = {'institution':'orgao','organizer':'banca'}.get(scope_for(handoff_policy,url)['kind'])
        if kind is None:
            continue
        contest = outcome['contest_id']
        row = connection.execute('''SELECT snapshot->'beneficiary' FROM public.dentro_iaia_official_act_snapshot
            WHERE contest_id=%s ORDER BY revision DESC LIMIT 1''',(contest,)).fetchone()
        if row is None:
            continue
        beneficiary, = row
        scope = _beneficiary_scope(beneficiary)
        if scope not in scopes:
            continue
        proof = {'artifact_id':artifact_id, 'contest_id':contest, 'opening_url':outcome['opening_url']}
        _record(connection,[scope],kind,contest+':'+digest(url.encode()),day,url,proof)


def record_dossier_event(connection, snapshot, event, generation, attempt, proof_digest):
    """Register the exact organizer event after its signed dossier proof commits."""
    scope = _beneficiary_scope(snapshot['beneficiary'])
    if scope is None:
        return
    day, = connection.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
    contest = snapshot['contest_id']
    proof = {'contest_id':contest, 'generation':generation, 'attempt':attempt, 'proof_digest':proof_digest}
    key = contest+':'+digest(canonical([event['organizer'],event['id']]))
    # A self-run event lives on the issuer's own portal, which record_event also files as orgao.
    kind = 'orgao' if event['organizer'] == 'institution' else 'banca'
    _record(connection,[scope],kind,key,day,event['url'],proof)


def current(connection, scope, *, as_of=None):
    """Return the latest verified observation for each route in the exact scope."""
    return connection.execute('''WITH latest AS (
        SELECT DISTINCT ON (kind,route_key) kind,url,evidence,observed_on,recorded_at,evidence_sha256
        FROM public.dentro_iaia_official_source_history WHERE scope=%s
        ORDER BY kind,route_key,observed_on DESC,recorded_at DESC,evidence_sha256 DESC
    ), urls AS (
        SELECT DISTINCT ON (kind,url) kind,url,evidence,observed_on FROM latest
        ORDER BY kind,url,observed_on DESC,recorded_at DESC,evidence_sha256 DESC
    ) SELECT kind,url,evidence FROM urls
      WHERE %s::date IS NULL OR observed_on BETWEEN %s::date-30 AND %s::date
      ORDER BY kind,url''',(scope,as_of,as_of,as_of)).fetchall()


def reuse_and_queue(connection, scope, today):
    """Return verified routes and coalesce gaps under the same lock used by verification."""
    if not applicable(scope):
        raise ValueError('Inapplicable discovery scope')
    with connection.transaction():
        connection.execute('SELECT pg_advisory_xact_lock(1313093)')
        known = current(connection,scope)
        kinds = {kind for kind, _, _ in known}
        if 'diario' in kinds:
            from rebuild.listings import supplemental_archive
            supplemental_archive.enqueue(connection, [(scope, 'diario')])
        missing = [kind for kind in KINDS if kind not in kinds]
        for kind in missing:
            connection.execute('''INSERT INTO public.dentro_iaia_official_source_discovery
                (scope,kind,requested_on) VALUES (%s,%s,%s) ON CONFLICT (scope,kind) DO NOTHING''',
                (scope,kind,today))
    return known, missing
