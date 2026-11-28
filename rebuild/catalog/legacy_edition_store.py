"""Fence a recovered exact opening to its settled reference and official acquisition."""

from psycopg.types.json import Jsonb

from rebuild.core.text import dates, normalized
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.core.encoding import canonical, digest
from rebuild.listings import daily_edition_store as intake
from rebuild.listings.dossier_queue import enroll_edition
from rebuild.catalog.edition_authorization_link import authorization_issue, authorization_scope_digest, cited_authorization
from rebuild.catalog.edition_full_allocation import reviewed_workplace_facts
from rebuild.catalog.edition_opening_policy import _NUMBER, _agency_key
from rebuild.catalog.official_catalog_wire import validate_envelope
from rebuild.catalog.reviewed_reference_scope import lock_reference_scope
from rebuild.delivery.contract import digest as envelope_digest


_REFERENCE = '''SELECT o.sequence,o.envelope,o.envelope_digest,i.name,i.government_level,i.power
FROM public.dentro_iaia_official_outbox o
JOIN public.dentro_iaia_institution i ON i.institution_id=o.envelope#>>'{payload,opening,issuer_id}'
WHERE NOT EXISTS (
    SELECT 1 FROM public.dentro_iaia_official_withdrawal w WHERE w.reference_sequence=o.sequence
) AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_official_outbox newer
    WHERE newer.contest_id=o.contest_id AND newer.revision>o.revision)'''


def _reference(row, candidate):
    sequence, envelope, fingerprint, name, level, power = row
    validate_envelope(envelope)
    publication = candidate['publication']
    source, opening = (envelope['payload'][key] for key in ('source','opening'))
    heading = _NUMBER.match(normalized(publication['title']))
    if (heading is None or int(heading[1]) != opening['number']
            or dates(publication['title']) != {opening['signed_on']}
            or envelope['sequence'] != sequence or envelope_digest(envelope) != fingerprint
            or envelope['payload']['variant'] != 'reference' or source.get('section') != 3
            or source['published_on'] != publication['date']
            or str(source['printed_page']) != publication['locator']['page']
            or _agency_key(name) not in {_agency_key(part) for part in publication['issuer'].split('/')}
            or level != 'federal' or power not in ('executive','legislative','judiciary')):
        return None
    return sequence, envelope['payload'], name, level, power


def known_reference(connection, candidate):
    """Find one exact previously published native anchor at the candidate's official locator."""
    publication = candidate['publication']
    rows = connection.execute(_REFERENCE + """ AND o.ack IS NOT NULL AND o.envelope#>>'{payload,source,published_on}'=%s
        AND o.envelope#>>'{payload,source,printed_page}'=%s ORDER BY o.sequence DESC LIMIT 16""",
        (publication['date'], publication['locator']['page'])).fetchall()
    matches = [bound for row in rows if (bound := _reference(row, candidate)) is not None]
    return matches[0] if len(matches) == 1 else None


def retain_recovery(connection, work, sequence, proof):
    """Commit source evidence and consume the real candidate only under its valid lease."""
    identity = proof['evidence']['authorization_link']['identity']
    fingerprint = digest(canonical(proof))
    with connection.transaction():
        intake.checkpoint_locked(connection, work)
        if not intake.lease_locked(connection, work):
            return 'lease_lost'
        connection.execute('''INSERT INTO public.dentro_iaia_legacy_edition_recovery
            (candidate_id,authorization_key,reference_sequence,proof,proof_digest)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT (candidate_id) DO NOTHING''',
            (work['id'], act_key(identity), sequence, Jsonb(proof), fingerprint))
        row = connection.execute('''SELECT reference_sequence,proof_digest
            FROM public.dentro_iaia_legacy_edition_recovery WHERE candidate_id=%s''', (work['id'],)).fetchone()
        if row != (sequence, fingerprint):
            raise ValueError('Recovered opening differs from its immutable acquisition')
        connection.execute("""UPDATE public.dentro_iaia_daily_edition_intake
            SET state='existing',issue='verified_legacy_edition_recovery',manifest=%s,approval=%s,
                lease=NULL,leased_until=NULL WHERE candidate_id=%s""", (Jsonb(proof), Jsonb({'legacy_recovery': fingerprint}), work['id']))
        contest = recovery_contest(connection, sequence, work['candidate'], proof)
        if contest is not None:
            enroll_edition(connection, contest, {**work, 'manifest': proof, 'approval': {'legacy_recovery': fingerprint}})
        return 'existing'


def recovery_contest(connection, sequence, candidate, proof):
    """Resolve an acquired recovery to its still-current signed original opening."""
    row = connection.execute(_REFERENCE + ' AND o.ack IS NOT NULL AND o.sequence=%s', (sequence,)).fetchone()
    bound = _reference(row, candidate) if row else None
    if bound is None:
        return None
    payload = bound[1]
    if proof['reference_sequence'] != sequence or proof['first_page_digest'] != payload['source']['document_digest']:
        raise ValueError('Recovered proof differs from the exact native anchor')
    return payload['contest_id']


def ready_recovery(connection, authorization):
    """Resolve a stored proof to the still-current canonical ID and exactly authorized role."""
    key = act_key(authorization['identity'])
    rows = connection.execute('''SELECT r.reference_sequence,r.proof,r.proof_digest,i.candidate,i.candidate_id,
        i.run_id,i.root_id,i.publication_day,i.checkpoint_attempt,i.receipt_digest
        FROM public.dentro_iaia_legacy_edition_recovery r
        JOIN public.dentro_iaia_daily_edition_intake i USING (candidate_id)
        WHERE r.authorization_key=%s AND i.state='existing' AND i.conflict_at IS NULL
        ORDER BY i.candidate_id LIMIT 2 FOR UPDATE OF i''', (key,)).fetchall()
    if not rows:
        return None
    if len(rows) != 1:
        return {'status': 'pending', 'reason': 'authorization_multiple_opening_allocations'}
    sequence, proof, fingerprint, candidate, candidate_id, run, root, day, attempt, receipt = rows[0]
    if digest(canonical(proof)) != fingerprint:
        raise ValueError('Stored opening recovery differs from its immutable proof')
    intake.checkpoint_locked(connection, {'id': candidate_id, 'run': run, 'root': root, 'day': day,
                                         'attempt': attempt, 'receipt': receipt})
    row = connection.execute(_REFERENCE + ' AND o.ack IS NOT NULL AND o.sequence=%s', (sequence,)).fetchone()
    bound = _reference(row, candidate) if row else None
    if bound is None:
        return {'status': 'pending', 'reason': 'authorization_existing_opening_unverified'}
    if (proof['reference_sequence'] != sequence
            or proof['first_page_digest'] != bound[1]['source']['document_digest']):
        raise ValueError('Recovered proof differs from the exact native anchor')
    contest = bound[1]['contest_id']
    lock_reference_scope(connection, contest)
    allocation = proof['evidence']['authorization_link']['allocation']
    return {'contest_id': contest, 'proof': proof, 'bound': bound, 'candidate': candidate,
            'city_facts': reviewed_workplace_facts(connection, allocation, bound[1]['offering'])}


def opening_from_recovery(prepared, authorization):
    """Bind the recovered allocation to the exact current authorized roles."""
    proof, candidate = prepared['proof'], prepared['candidate']
    _, reference, issuer_name, level, power = prepared['bound']
    opening, evidence = reference['opening'], proof['evidence']
    link = evidence['authorization_link']
    decision = {'signed_on': opening['signed_on'], 'authorization_link': link}
    issue = authorization_issue({'candidate': candidate}, decision, issuer_name, authorization)
    if issue is not None:
        return issue, None
    scope = link['allocation']
    act = {
        'identity': {'issuer_id': opening['issuer_id'], 'kind': 'edital',
                     'identifier': str(opening['number']), 'signed_on': opening['signed_on']},
        'references': [authorization['identity']],
        'beneficiary': {**authorization['beneficiary'], 'level': level, 'power': power},
        'lifecycle': evidence['registration_stage'],
        'published_on': reference['source']['published_on'],
        'source': {'url': candidate['publication']['url'], 'document_digest': evidence['document_digest'],
                   'proof_id': digest(canonical(proof))},
        'facts': {'it_status': scope['it_status'], 'workplace_ufs': scope['workplace_ufs'],
                  'registration_source': evidence['registration_source'],
                  'authorized_scope_digest': authorization_scope_digest(authorization),
                  **prepared.get('city_facts', {})},
    }
    return None, act



def pending_legacy_reference(connection, authorization):
    """Hold only where the original native opening explicitly cites this exact authorization."""
    rows = connection.execute(_REFERENCE + """ AND left(lower(i.name),16)=left(lower(%s),16)
        AND o.envelope#>>'{payload,source,published_on}'>=%s ORDER BY o.sequence DESC LIMIT 32""",
        (authorization['beneficiary']['name'], authorization['identity']['signed_on'])).fetchall()
    name = _agency_key(authorization['beneficiary']['name'])
    return any(_agency_key(row[3]) == name and _reference_authorization(connection, row) == authorization['identity']
               for row in rows)


def _reference_authorization(connection, reference):
    sequence, message, fingerprint, *_ = reference
    validate_envelope(message)
    if message['sequence'] != sequence or envelope_digest(message) != fingerprint:
        raise ValueError('Stored native reference differs from its signed message')
    payload = message['payload']
    proof = payload['opening']['proof']
    source = payload['source']
    if source.get('section') != 3:
        return None
    row = connection.execute("""SELECT candidate FROM public.dentro_iaia_native_candidate
        WHERE candidate_id=%s AND content_digest=%s AND page=%s""",
        (proof['candidate_id'], source['document_digest'], proof['physical_page'])).fetchone()
    if row is None or digest(canonical(row[0])) != proof['candidate_id']:
        return None
    words = row[0]['words'][proof['start']:proof['stop']]
    return cited_authorization(' '.join(word['text'] for word in words))


def release_recovered_authorization(connection):
    """Wake one exact held authorization when a later verified opening recovery arrives."""
    connection.execute("""WITH ready AS (
        SELECT i.run_id,i.root_id,i.publication_day,i.attempt,i.ordinal
        FROM public.dentro_iaia_official_act_intake i
        JOIN public.dentro_iaia_date_range_checkpoint c USING (run_id,root_id,publication_day,attempt)
        WHERE i.state IN ('pending','held') AND i.claim_token IS NULL
          AND i.reason='authorization_legacy_opening_pending'
          AND (i.state='held' OR i.available_at>clock_timestamp())
          AND EXISTS (SELECT 1 FROM public.dentro_iaia_legacy_edition_recovery r
              WHERE r.proof#>'{evidence,authorization_link,identity}'=c.payload->'official_acts'->i.ordinal->'identity')
        ORDER BY i.available_at LIMIT 1 FOR UPDATE OF i SKIP LOCKED
    ) UPDATE public.dentro_iaia_official_act_intake i
        SET state='pending',reason=NULL,tries=0,available_at=clock_timestamp()
    FROM ready WHERE (i.run_id,i.root_id,i.publication_day,i.attempt,i.ordinal)=
                     (ready.run_id,ready.root_id,ready.publication_day,ready.attempt,ready.ordinal)""")


def recovery_targets(connection):
    """Rotate through unrecovered signed references and return one native-proven citation."""
    with connection.transaction():
        connection.execute('''INSERT INTO public.dentro_iaia_legacy_recovery_cursor (singleton)
            VALUES (true) ON CONFLICT DO NOTHING''')
        after, ceiling = connection.execute('''SELECT after_sequence,until_sequence
            FROM public.dentro_iaia_legacy_recovery_cursor WHERE singleton FOR UPDATE''').fetchone()
        if after == ceiling:
            after = 0
            ceiling, = connection.execute('''SELECT coalesce(max(sequence),0)
                FROM public.dentro_iaia_official_outbox''').fetchone()
        row = connection.execute(_REFERENCE + """ AND o.sequence>%s AND o.sequence<=%s
            AND o.ack IS NOT NULL AND o.envelope#>>'{payload,source,section}'='3'
            AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_legacy_edition_recovery r
                            WHERE r.reference_sequence=o.sequence)
            ORDER BY o.sequence LIMIT 1""", (after, ceiling)).fetchone()
        # Advance before proof and HTTP work. Rejected or interrupted targets return on the next pass.
        connection.execute('''UPDATE public.dentro_iaia_legacy_recovery_cursor
            SET after_sequence=%s,until_sequence=%s WHERE singleton''', (row[0] if row else ceiling, ceiling))
    return [row] if row and _reference_authorization(connection, row) is not None else []


def seed_recovery_candidate(connection, observed, candidate):
    """Insert the exact official archive result as a regular durable edition candidate."""
    identity = intake.key(candidate)
    with connection.transaction():
        intake.checkpoint_locked(connection, observed)
        inserted = connection.execute('''INSERT INTO public.dentro_iaia_daily_edition_intake
            (candidate_id,source_kind,publication_day,run_id,root_id,checkpoint_attempt,receipt_digest,candidate,
             conflict_at,issue)
            SELECT %s,%s,%s,%s,%s,%s,%s,%s,conflict.detected_at,
                   CASE WHEN conflict.detected_at IS NOT NULL THEN 'conflicting_official_observation' END
            FROM (VALUES (1)) AS single LEFT JOIN public.dentro_iaia_daily_edition_conflict conflict
              ON conflict.candidate_id=%s ON CONFLICT DO NOTHING''',
            (identity,candidate['source'],observed['day'],observed['run'],observed['root'],
             observed['attempt'],observed['receipt'],Jsonb(candidate),identity)).rowcount
        return bool(inserted)
