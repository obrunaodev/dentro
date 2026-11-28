"""Allocate durable contest IDs against current reviewed opening declarations."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.extraction.queue import StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.catalog.act_identity_store import _with_current
from rebuild.catalog.contest_opening import derive_opening, opening_edition, opening_edition_key, opening_key
from rebuild.catalog.handoff_contest_identity import with_current_handoff_opening


def _pending(proof_id, reason):
    return {'status':'pending','review_proof_id':proof_id,'contest_id':None,'reason':reason}


def _result(proof_id, contest_id, observation, association):
    return {'status':'assigned','review_proof_id':proof_id,'contest_id':str(contest_id),
            'association':association,'observation':observation,'fact_approval':False}


def _checked_observation(key, observation, checksum):
    if digest(canonical(observation)) != checksum or key not in (opening_key(observation),opening_edition_key(observation)):
        raise ValueError('Stored contest opening differs from its immutable observation')
    return observation


def _same_opening(stored, current):
    if 'issuer_binding_id' in stored and 'issuer_binding_id' in current:
        # Keep the first reviewed binding in immutable history. The caller
        # independently locks and verifies the current binding on every use.
        return {**stored,'issuer_binding_id':current['issuer_binding_id']} == current
    return stored == current


def _existing(connection, proof_id, observation):
    row = connection.execute('''SELECT contest_id,opening_key,observation,observation_digest
        FROM public.dentro_iaia_contest_opening WHERE review_proof_id=%s''',(proof_id,)).fetchone()
    if row is None:
        return None
    contest_id,key,stored,checksum = row
    if not _same_opening(_checked_observation(key,stored,checksum),observation):
        raise StaleWork('An assigned contest proof no longer replays its exact opening declaration')
    return _result(proof_id,contest_id,observation,'replayed')


def _assign_locked(connection, proof_id, _proof, observation):
    family = opening_key(observation)
    connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1313072))',(family,))
    prior = _existing(connection,proof_id,observation)
    if prior is not None:
        return prior
    issuer,serial,year = opening_edition(observation)
    editions_present, = connection.execute(
        "SELECT to_regclass('public.dentro_iaia_daily_edition_outbox') IS NOT NULL").fetchone()
    if editions_present and connection.execute('''SELECT 1 FROM public.dentro_iaia_daily_edition_outbox
        WHERE institution_id=%s AND opening_number=%s AND signed_year=%s''',(issuer,serial,year)).fetchone():
        return _pending(proof_id,'official_opening_already_anchored')
    anchor = connection.execute('''SELECT review_proof_id,contest_id,opening_key,observation,observation_digest
        FROM public.dentro_iaia_contest_opening WHERE review_proof_id=anchor_proof_id
          AND observation#>>'{issuer,institution_id}'=%s
          AND ltrim(split_part(observation#>>'{opening,number}','/',1),'0')=%s
          AND left(observation#>>'{opening,act_date}',4)=%s''',(issuer,str(serial),f'{year:04d}')).fetchone()
    if anchor is None:
        anchor_id,contest_id,association = proof_id,uuid4(),'new'
        key = opening_edition_key(observation)
    else:
        # The self-reference still requires the saved anchor key, including pre-year anchors.
        anchor_id,contest_id,key,stored,checksum = anchor
        original = _checked_observation(key,stored,checksum)
        fields = ('scope_id','issuer','opening','subject','declaration_sha256')
        # Exact declaration and physical scope allow another receipt to support the same UUID.
        if any(original[field] != observation[field] for field in fields):
            return _pending(proof_id,'conflicting_opening_proof')
        association = 'same_scope'
    connection.execute('''INSERT INTO public.dentro_iaia_contest_opening
        (review_proof_id,contest_id,anchor_proof_id,opening_key,observation,observation_digest)
        VALUES (%s,%s,%s,%s,%s,%s)''',(proof_id,contest_id,anchor_id,key,Jsonb(observation),digest(canonical(observation))))
    return _result(proof_id,contest_id,observation,association)


def with_current_contest_opening(connection, proof_id, operation, *, pending, issuer_binding_id=None):
    """Dispatch an opening operation through its explicitly selected current authority."""
    if issuer_binding_id is not None:
        return with_current_handoff_opening(connection,proof_id,issuer_binding_id,operation,pending)
    return _with_current(connection,proof_id,operation,derive=derive_opening,pending=pending)


def assign_contest_identity(connection, proof_id, *, issuer_binding_id=None):
    """Allocate or reuse an opaque contest ID while holding the current reviewed opening authority."""
    return with_current_contest_opening(connection,proof_id,_assign_locked,pending=_pending,
                                        issuer_binding_id=issuer_binding_id)


def read_contest_identity(connection, proof_id, *, issuer_binding_id=None):
    """Read a stored contest ID through its current exact opening proof."""
    def lookup(connection,proof_id,_proof,observation):
        previous = _existing(connection,proof_id,observation)
        return previous if previous is not None else _pending(proof_id,'contest_identity_unassigned')
    return with_current_contest_opening(connection,proof_id,lookup,pending=_pending,
                                        issuer_binding_id=issuer_binding_id)
