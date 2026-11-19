"""Resumable enrollment of committed official approvals into the dossier queue."""

from rebuild.catalog import legacy_edition_store, lifecycle_wire, official_catalog_wire, wire
from rebuild.institutions.source import canonical, digest
from rebuild.listings import dossier_queue


# Each cursor advances only after accepting or explicitly excluding its current source record.
_SOURCES = {
    'act': ("""SELECT sequence,contest_id
        FROM public.dentro_iaia_official_act_outbox WHERE sequence>%s ORDER BY sequence LIMIT 1""", 0),
    'edition': ("""SELECT sequence,contest_id,candidate_id,envelope,envelope_digest
        FROM public.dentro_iaia_daily_edition_outbox WHERE sequence>%s ORDER BY sequence LIMIT 1""", 0),
    'legacy': ("""SELECT reference_sequence,candidate_id,proof,proof_digest
        FROM public.dentro_iaia_legacy_edition_recovery WHERE reference_sequence>%s ORDER BY reference_sequence LIMIT 1""", 0),
    'prior': ("""SELECT candidate_id,contest_id,expected_digest
        FROM public.dentro_iaia_contest_dossier WHERE candidate_id>%s ORDER BY candidate_id LIMIT 1""", ''),
}


def _envelope(envelope, fingerprint, sequence, contest, validator):
    validator(envelope)
    if (wire.digest(envelope) != fingerprint or envelope['sequence'] != sequence
            or envelope['payload']['contest_id'] != str(contest)):
        raise ValueError('Historical dossier authority differs from the signed catalog record')
    return envelope['payload']


def _act(connection, row):
    _, contest = row
    # A partial replay must never reactivate superseded evidence merely because its sequence comes first.
    sequence, revision, envelope, fingerprint, snapshot = connection.execute('''SELECT
        o.sequence,o.revision,o.envelope,o.envelope_digest,s.snapshot
        FROM public.dentro_iaia_official_act_outbox o
        JOIN public.dentro_iaia_official_act_snapshot s USING (contest_id,revision)
        WHERE contest_id=%s ORDER BY o.revision DESC LIMIT 1''', (contest,)).fetchone()
    payload = _envelope(envelope, fingerprint, sequence, contest, lifecycle_wire.validate_envelope)
    if payload != lifecycle_wire.public_snapshot(snapshot):
        raise ValueError('Historical dossier act snapshot differs from the signed catalog record')
    dossier_queue.enroll_act(connection, contest, revision)
    return True


def _edition(connection, row):
    sequence, contest, identity, envelope, fingerprint = row
    payload = _envelope(envelope, fingerprint, sequence, contest, official_catalog_wire.validate_envelope)
    work = dossier_queue.active_edition(connection, identity)
    if work is None:
        return False
    if payload['source']['document_digest'] != work['manifest']['document_digest']:
        raise ValueError('Historical dossier edition differs from the signed source document')
    dossier_queue.enroll_edition(connection, contest, work, primary=True)
    return True


def _legacy(connection, row):
    sequence, identity, proof, fingerprint = row
    work = dossier_queue.active_edition(connection, identity)
    if work is None:
        return False
    if (work['manifest'] != proof or work['approval'] != {'legacy_recovery': fingerprint}
            or digest(canonical(proof)) != fingerprint):
        raise ValueError('Historical dossier recovery differs from its immutable approved proof')
    contest = legacy_edition_store.recovery_contest(connection, sequence, work['candidate'], proof)
    if contest is None:
        return False
    dossier_queue.enroll_edition(connection, contest, work)
    return True


def _prior(connection, row):
    identity, contest, fingerprint = row
    work = dossier_queue.active_edition(connection, identity)
    if work is None or digest(canonical(work['manifest'])) != fingerprint:
        return False
    from rebuild.catalog.edition_catalog import retained_contest

    if 'decision' not in work['approval'] or retained_contest(connection, work, work['approval']['decision']) != contest:
        return False
    dossier_queue.enroll_edition(connection, contest, work)
    return True


_REPLAY = {'act': _act, 'edition': _edition, 'legacy': _legacy, 'prior': _prior}


def replay(connection, *, limit=25):
    """Enroll at most the given number of approvals per source and commit each cursor step."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Dossier replay limit must be between 1 and 100 per source')
    result = {}
    for kind, (query, initial) in _SOURCES.items():
        examined = enrolled = 0
        for _ in range(limit):
            with connection.transaction():
                connection.execute('''INSERT INTO public.dentro_iaia_dossier_replay_cursor (kind,after_key)
                    VALUES (%s,%s) ON CONFLICT DO NOTHING''', (kind,str(initial)))
                after, = connection.execute('''SELECT after_key FROM public.dentro_iaia_dossier_replay_cursor
                    WHERE kind=%s FOR UPDATE''', (kind,)).fetchone()
                row = connection.execute(query, (type(initial)(after),)).fetchone()
                if row is None:
                    break
                enrolled += _REPLAY[kind](connection, row)
                connection.execute('''UPDATE public.dentro_iaia_dossier_replay_cursor SET after_key=%s WHERE kind=%s''',
                                   (str(row[0]),kind))
                examined += 1
        result[kind] = {'examined':examined,'eligible':enrolled}
    return result
