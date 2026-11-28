"""Commit a reviewed multi-page reference and its one official delivery atomically."""

from datetime import datetime, timezone
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.core.encoding import canonical, digest as provenance_digest
from rebuild.listings import daily_edition_store as intake
from rebuild.listings.dossier_queue import enroll_edition
from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.edition_authorization_link import authorization_issue, authorization_locked, link_opening, opening_evidence
from rebuild.catalog.edition_full_allocation import reviewed_workplace_facts
from rebuild.catalog.edition_opening_policy import _agency_key
from rebuild.catalog.legacy_edition_store import opening_from_recovery, pending_legacy_reference, ready_recovery
from rebuild.catalog.official_catalog_wire import validate_envelope
from rebuild.catalog.official_publisher import _lane
from rebuild.catalog.reviewed_reference_scope import lock_reference_scope
from rebuild.delivery.contract import digest


VERSION = '2.4.0'


def issuer(connection, identity, scope, source):
    """Resolve the printed legal name from an exact current directory or official seed."""
    if not isinstance(identity,str) or not 1<=len(identity)<=80 or (scope is not None and not isinstance(scope,str)):
        raise ValueError('Current official issuer identity required')
    connection.execute('SELECT pg_advisory_xact_lock_shared(1313012)')
    if scope is None and source=='bh':
        row = connection.execute('''SELECT name,last_snapshot FROM public.dentro_iaia_institution
            WHERE institution_id=%s AND government_level='municipal'
              AND provenance_kind IN ('directory_member','first_party_self_description')''',(identity,)).fetchone()
    elif scope is not None:
        connection.execute('SELECT pg_advisory_xact_lock_shared(1313013,hashtext(%s))',(scope,))
        row = connection.execute('''SELECT m.name,m.revision FROM public.dentro_iaia_directory_member m
            JOIN LATERAL (SELECT revision,outcome FROM public.dentro_iaia_directory_check
                WHERE scope_key=%s ORDER BY retrieved_at DESC,check_id DESC LIMIT 1) latest
              ON latest.revision=m.revision AND latest.outcome='observed'
            WHERE m.institution_id=%s''',
            (scope,identity)).fetchone()
    else:
        row = None
    if row is None:
        raise ValueError('The current official issuer is missing from the reviewed directory')
    return row


def _format_proof(source, evidence, proof, review_digest):
    page = proof['page']
    candidate = digest([source['document_digest'],page,proof['page_digest']])
    decision = digest([candidate,source['receipt_binding'],'owned-native-scope-v1'])
    return dict(review_proof_id=digest([review_digest,evidence,proof]),physical_page=page,
                start=proof['start'],stop=proof['stop'],candidate_id=candidate,decision_id=decision,
                decision_digest=digest([decision,source['qualification_id']]),source_manifest_digest=digest(source))


def _message(work, decision, sequence, anchor):
    candidate, manifest, approval = (work[key] for key in ('candidate','manifest','approval'))
    captured = manifest['capture']
    arrival = datetime.fromisoformat(manifest['retrieved_at']).astimezone(timezone.utc)
    source = {'kind':candidate['publisher_kind'],'publication_id':candidate['publication_id'],
              'published_on':candidate['date'],'source_url':candidate['gazette_url'],
              'document_digest':manifest['document_digest'],'origin_id':digest([work['id'],work['receipt'],captured]),
              'page_count':captured['page_count'],'receipt_binding':digest([work['receipt'],captured]),
              'qualification_id':decision['review_digest'],
              'received_at':arrival.isoformat(timespec='microseconds').replace('+00:00','Z')}
    opening,role = (_format_proof(source,kind,decision['proofs'][kind],decision['review_digest'])
                    for kind in ('opening','offering'))
    contest, act = (str(value or uuid4()) for value in anchor)
    offering = str(uuid4())
    payload = {'variant':'reference','contest_id':contest,'revision':1,'source_checked_at':source['received_at'],
               'source':source,'effective_scope':{'kind':'offering','act_id':act,'offering_id':offering},
               'opening':{'kind':'opening','issuer_id':approval['review']['issuer_id'],'number':decision['number'],
                          'edition_year':decision['edition_year'],'signed_on':decision['signed_on'],
                          'act_date_evidence':'printed_declaration' if decision['signed_on'] else 'printed_edition_year',
                          'proof':opening},
               'offering':{**decision['role'],'proof':role},
               'view':{'tier':'historical_reference','lifecycle':'verification_pending','it_status':'unresolved',
                       'territorial_match':'unresolved','workplace':None,'selection_eligible':False}}
    return validate_envelope({'schema_version':VERSION,'message_id':str(uuid4()),'kind':'catalog_revision',
                              'subject':'iaia-transfer','audience':'vps-transfer','stream':'iaia-events',
                              'sequence':sequence,'payload_digest':digest(payload),'payload':payload})


def _existing(connection, issuer_id, serial, year, work, decision):
    row = connection.execute('''SELECT o.sequence,o.contest_id,i.manifest,i.approval
        FROM public.dentro_iaia_daily_edition_outbox o
        JOIN public.dentro_iaia_daily_edition_intake i USING (candidate_id)
        WHERE o.institution_id=%s AND o.opening_number=%s AND o.signed_year=%s''',(issuer_id,serial,year)).fetchone()
    if row:
        sequence,contest,manifest,approval = row
        review = work['approval']['review']
        same = (manifest['document_digest']==work['manifest']['document_digest']
                and approval['decision']['signed_on']==decision['signed_on']
                and all(approval['review'][part]==review[part] for part in ('opening','declaration')))
        return 'existing' if same else 'held',sequence,contest
    return None


def _legacy(connection, identity, serial, year, work, decision):
    row = connection.execute('''SELECT c.contest_id,a.act_id,c.observation,c.observation_digest
        FROM public.dentro_iaia_contest_opening c LEFT JOIN public.dentro_iaia_opening_act a
          ON a.opening_proof_id=c.review_proof_id
        WHERE c.review_proof_id=c.anchor_proof_id AND c.observation#>>'{issuer,institution_id}'=%s
          AND ltrim(split_part(c.observation#>>'{opening,number}','/',1),'0')=%s
          AND left(c.observation#>>'{opening,act_date}',4)=%s''',(identity,str(serial),str(year))).fetchone()
    if row is None:
        return None,None,None
    contest,act,old,checksum = row
    if (provenance_digest(canonical(old))!=checksum or old['opening']['act_date']!=decision['signed_on']
            or old['source']['document_digest'] not in work['manifest']['artifacts']):
        return 'held',contest,act
    lock_reference_scope(connection,str(contest))
    already = connection.execute('''SELECT 1 FROM public.dentro_iaia_official_outbox WHERE contest_id=%s
        UNION ALL SELECT 1 FROM public.dentro_iaia_replacement_outbox WHERE contest_id=%s LIMIT 1''',(contest,contest)).fetchone()
    return ('existing' if already else None),contest,act


def _finish(connection, identity, state, issue=None):
    connection.execute('''UPDATE public.dentro_iaia_daily_edition_intake
        SET state=%s,lease=NULL,leased_until=NULL,issue=%s WHERE candidate_id=%s''',(state,issue,identity))


def enqueue(connection, work, decision):
    """Fence the settled receipt, exact approval and canonical contest before allocating a sequence."""
    saved = work['approval']
    reviewed = saved['review']
    identity, serial, year = reviewed['issuer_id'],decision['number'],decision['edition_year']
    with connection.transaction():
        authority = issuer(connection,identity,reviewed['issuer_scope'],work['source'])
        saved_decision = saved['decision']
        link = decision.get('authorization_link') or {}
        if (link.get('reason') == 'collective_authorization_requires_reconciliation'
                and saved_decision.get('authorization_link') != link):
            raise ValueError('Collective authorization requires retained original proof')
        comparable = {key:value for key,value in decision.items()
                      if key != 'authorization_link' or key in saved_decision}
        if list(authority)!=saved['authority'] or comparable!=saved_decision:
            raise ValueError('Exact full-edital approval differs from the current evidence or issuer')
        intake.checkpoint_locked(connection,work)
        if not intake.lease_locked(connection,work):
            return {'state':'lease_lost'}
        # Legacy and complete-edital publishers serialize the same issuer and opening family.
        family = digest([identity,serial])
        connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313072))',(family,))
        prior = _existing(connection,identity,serial,year,work,decision)
        if prior:
            state,sequence,contest = prior
            _finish(connection,work['id'],state,'canonical_opening_requires_reconciliation' if state=='held'
                    else 'official_opening_already_published')
            if state == 'existing':
                enroll_edition(connection,contest,work)
            return {'state':state,'sequence':sequence,'contest_id':str(contest)}
        state,contest,act = _legacy(connection,identity,serial,year,work,decision)
        if state:
            _finish(connection,work['id'],state,'legacy_opening_requires_reconciliation' if state=='held'
                    else 'official_opening_already_published')
            if state == 'existing':
                enroll_edition(connection,contest,work)
            return {'state':state,'contest_id':str(contest)}
        if work['source'] == 'bh':
            _lane(connection)
            if _joint_anchor(connection, work['candidate']['gazette_url']):
                issue = 'joint_opening_requires_reconciliation'
                _finish(connection, work['id'], 'held', issue)
                return {'state':'held','issue':issue}
        issue,contest = link_opening(connection,work,decision,authority[0],contest)
        if issue == 'authorization_reference_unassigned':
            connection.execute("""UPDATE public.dentro_iaia_daily_edition_intake
                SET lease=NULL,leased_until=NULL,issue=%s,next_attempt=clock_timestamp()+interval '6 hours'
                WHERE candidate_id=%s""",(issue,work['id']))
            return {'state':'deferred','issue':issue}
        if issue:
            _finish(connection,work['id'],'held',issue)
            return {'state':'held','issue':issue,'contest_id':str(contest) if contest else None}
        sequence = _lane(connection)+1
        envelope = _message(work,decision,sequence,(contest,act))
        contest = envelope['payload']['contest_id']
        connection.execute('''INSERT INTO public.dentro_iaia_daily_edition_outbox
            (sequence,message_id,candidate_id,institution_id,opening_number,signed_year,contest_id,envelope,envelope_digest)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (sequence,envelope['message_id'],work['id'],identity,serial,year,contest,Jsonb(envelope),digest(envelope)))
        connection.execute("UPDATE public.dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events'",(sequence,))
        _finish(connection,work['id'],'queued')
        enroll_edition(connection,contest,work,primary=True)
    return {'state':'queued','sequence':sequence,'contest_id':contest}


def _joint_anchor(connection, gazette_url):
    present, = connection.execute("SELECT to_regclass('public.dentro_iaia_joint_reference_outbox') IS NOT NULL").fetchone()
    return present and connection.execute('''SELECT 1 FROM public.dentro_iaia_joint_reference_outbox
        WHERE envelope#>>'{payload,source,source_url}'=%s LIMIT 1''', (gazette_url,)).fetchone() is not None



def reconcile_authorization(connection, authorization):
    """Reuse a previously approved opening's catalog ID before publishing its authorization."""
    if authorization['lifecycle'] != 'authorized':
        return None
    identity = authorization['identity']
    with connection.transaction():
        candidates = connection.execute(f"""SELECT {intake._READ} FROM public.dentro_iaia_daily_edition_intake
            WHERE state IN ('existing','queued') AND conflict_at IS NULL
              AND approval#>>'{{decision,authorization_link,status}}'='verified'
              AND approval#>'{{decision,authorization_link,identity}}'=%s
            ORDER BY candidate_id LIMIT 2 FOR UPDATE""", (Jsonb(identity),)).fetchall()
        if not candidates:
            prepared = ready_recovery(connection, authorization)
            if prepared is None:
                return ({'status': 'pending', 'reason': 'authorization_legacy_opening_pending'}
                        if pending_legacy_reference(connection, authorization) else None)
            if prepared.get('status') == 'pending':
                return prepared
            return _publish_link(connection, authorization, prepared['contest_id'],
                                 lambda authority: opening_from_recovery(prepared, authority))
        if len(candidates) != 1:
            return {'status': 'pending', 'reason': 'authorization_multiple_opening_allocations'}
        work = dict(zip(intake._FIELDS, candidates[0], strict=True))
        _check_retained_opening(connection, work)
        decision = work['approval']['decision']
        review = work['approval']['review']
        issuer_name = work['approval']['authority'][0]
        contest = retained_contest(connection, work, decision)
        if contest is None:
            return {'status': 'pending', 'reason': 'authorization_existing_opening_unverified'}
        scope = _issuer_scope(connection, review['issuer_id'], issuer_name)
        def prepare(authority):
            issue = authorization_issue(work, decision, issuer_name, authority)
            if issue is not None:
                return issue, None
            cities = reviewed_workplace_facts(connection, decision['authorization_link'].get('allocation', {}), decision['role'])
            return None, opening_evidence(work, decision, authority, institution_scope=scope, city_facts=cities)

        return _publish_link(connection, authorization, contest, prepare)


class _LinkHeld(ValueError):
    """Roll back a tentative catalog revision if its authoritative scope cannot link."""


def _publish_link(connection, authorization, contest, prepare):
    try:
        with connection.transaction():
            first = publish_act(connection, authorization, contest_id=contest)
            if first['status'] == 'pending':
                return first
            _, authority, stage = authorization_locked(connection, authorization['identity'])
            if stage in ('suspended','cancelled','finalized'):
                raise _LinkHeld('authorization_lifecycle_requires_review')
            issue, opening = prepare(authority)
            if issue is not None:
                raise _LinkHeld(issue)
            outcome = publish_act(connection, opening, contest_id=contest)
            if outcome['status'] == 'pending':
                raise _LinkHeld(outcome['reason'])
            return outcome
    except _LinkHeld as error:
        return {'status': 'pending', 'reason': str(error)}


def _check_retained_opening(connection, work):
    intake.checkpoint_locked(connection, work)
    saved = work['approval']
    review = saved['review']
    authority = issuer(connection, review['issuer_id'], review['issuer_scope'], work['source'])
    if list(authority) != saved['authority']:
        raise ValueError('Reviewed authorization anchor no longer matches its issuer authority')


def retained_contest(connection, work, decision):
    """Revalidate the contest identity assigned to an already accepted full edition."""
    identity = work['approval']['review']['issuer_id']
    number, year = decision['number'], decision['edition_year']
    family = digest([identity, number])
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313072))', (family,))
    prior = _existing(connection, identity, number, year, work, decision)
    if prior is not None:
        return prior[2] if prior[0] == 'existing' else None
    state, contest, _ = _legacy(connection, identity, number, year, work, decision)
    return contest if state == 'existing' else None


def _issuer_scope(connection, identity, issuer_name):
    row = connection.execute("""SELECT name,government_level,power FROM public.dentro_iaia_institution
        WHERE institution_id=%s AND provenance_kind IN ('directory_member','first_party_self_description')""",
        (identity,)).fetchone()
    if (row is not None and _agency_key(row[0]) == _agency_key(issuer_name)
            and row[1] == 'federal' and row[2] in ('executive','legislative','judiciary')):
        return row[1:]
    return None
