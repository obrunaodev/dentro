"""Retain source-fenced workplace hypotheses without approving catalog facts."""
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from rebuild.evidence.source import _resolve_metadata_locked
from rebuild.extraction.queue import _identity, StaleWork
from rebuild.extraction.validation import decide
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.native.cells import prove_cells
from rebuild.repair.store import _context_page, RULE_VERSION as CELL_RULE
from rebuild.catalog.act_evidence import _checkpoint_reason, _checkpoint_rows, _origin
from rebuild.catalog.reviewed_allocation import RULE_VERSION, _select_cells, validate_locators


@dataclass(frozen=True)
class _Binding:
    context: dict
    lineage: dict
    native_decision: dict
    qualification: tuple


def _nomination(run_id, origin_id, page, qualification_id, locators):
    for value in (run_id, origin_id, qualification_id):
        _identity(value)
    if type(page) is not int or not 1 <= page <= 2000:
        raise ValueError('Bounded original allocation page required')
    validate_locators(locators)
    return (run_id, origin_id, page, qualification_id, locators)


def _qualification(connection, qualification_id):
    # Row versions detect a changed artifact during the unlocked proof calculation.
    return connection.execute('''SELECT q.native_candidate_id,q.layout_candidate_id,q.native_policy_revision,
        q.rule_version,l.content_digest,l.page,l.method_version,l.models_digest,l.configuration_digest,l.cache_key,
        q.xmin::text,l.xmin::text,n.xmin::text
        FROM public.dentro_iaia_layout_qualification q
        JOIN public.dentro_iaia_layout_candidate l ON l.candidate_id=q.layout_candidate_id
        JOIN public.dentro_iaia_native_candidate n ON n.candidate_id=q.native_candidate_id
        WHERE q.decision_id=%s''', (qualification_id,)).fetchone()


def _binding(connection, nomination):
    run_id, origin_id, page, qualification_id, _ = nomination
    context, native_id = _context_page(connection, run_id, page)
    if digest(canonical(list(context.values()))) != run_id:
        raise ValueError('Allocation native run identity differs')
    mode = connection.execute('''SELECT inputs->>'adapter' FROM public.dentro_iaia_listing_scan
        WHERE scan_id=%s''', (context['scan_id'],)).fetchone()
    if mode != ('handoff-v1',):
        raise ValueError('Allocation requires a qualified handoff-v1 attachment')
    version = _resolve_metadata_locked(connection, context['source_key'], context['listing_key'],
                                       context['publication_id'], context['item_digest'])
    receipt, provenance = _origin(connection, version, origin_id, context['content_digest'])
    checkpoint = _checkpoint_rows(connection, run_id, page, page).get(page)
    qualification = _qualification(connection, qualification_id)
    if (_checkpoint_reason(checkpoint, context) is not None or qualification is None
            or (qualification[0], *qualification[2:6])
            != (native_id, context['policy_revision'], CELL_RULE, context['content_digest'], page)):
        raise StaleWork('Allocation requires the current qualified native and layout page')
    lineage = {'source_key': version.source, 'origin_id': origin_id, 'receipt_binding': receipt,
               'native_policy_revision': context['policy_revision'], 'native_decision_id': checkpoint[2],
               'native_candidate_id': native_id, 'layout_candidate_id': qualification[1],
               'qualification_id': qualification_id, 'cell_rule_version': CELL_RULE, **provenance}
    return _Binding(context, lineage, checkpoint[5], qualification)


def _payloads(connection, qualification_id):
    row = connection.execute('''SELECT n.candidate,l.candidate,q.proof
        FROM public.dentro_iaia_layout_qualification q
        JOIN public.dentro_iaia_native_candidate n ON n.candidate_id=q.native_candidate_id
        JOIN public.dentro_iaia_layout_candidate l ON l.candidate_id=q.layout_candidate_id
        WHERE q.decision_id=%s''', (qualification_id,)).fetchone()
    if row is None:
        raise StaleWork('Allocation cell qualification is no longer available')
    return row


def _derive(binding, nomination, payloads):
    run_id, _, page, qualification_id, locators = nomination
    native, layout, stored_proof = payloads
    native_id, layout_id, policy, rule, body, _, version, models, config, key, *_ = binding.qualification
    if (digest(canonical(native)) != native_id or digest(canonical(layout)) != layout_id
            or digest(canonical([native_id, layout_id, policy, rule])) != qualification_id
            or layout.get('method') != {'name': 'docling-layout', 'version': version}
            or layout.get('models_manifest_sha256') != models
            or digest(canonical(layout.get('configuration'))) != config
            or digest(canonical([body, page, 'full-page', 'docling-layout', version, models, config])) != key
            or decide(native, binding.context, page) != binding.native_decision):
        raise ValueError('Allocation layout or native evidence differs from its stored identities')
    proof = prove_cells(native, layout)
    if proof != stored_proof:
        raise ValueError('Allocation cell qualification differs from native recomputation')
    evidence = _select_cells(native, layout, proof, locators)
    evidence.update(scope='printed_same_page_workplace_hypothesis', document_sha256=body,
                    original_page=page, run_id=run_id, lineage=binding.lineage,
                    cell_proof_sha256=digest(canonical(proof)))
    checksum = digest(canonical(evidence))
    identity = digest(canonical([RULE_VERSION, nomination, binding.lineage['receipt_binding']]))
    return identity, evidence, checksum


def _prepare(connection, nomination):
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        binding = _binding(connection, nomination)
    # Candidate hashing and physical cell comparisons do not hold authority locks.
    with connection.transaction():
        payloads = _payloads(connection, nomination[3])
    return binding, _derive(binding, nomination, payloads)


def _stored(connection, identity):
    return connection.execute('''SELECT run_id,origin_id,page,qualification_id,locators,
        rule_version,evidence,evidence_sha256 FROM public.dentro_iaia_reviewed_allocation
        WHERE candidate_id=%s''', (identity,)).fetchone()


def _recheck(connection, nomination, binding):
    connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
    if _binding(connection, nomination) != binding:
        raise StaleWork('Allocation authority changed during proof derivation')


def record(connection, run_id, origin_id, page, qualification_id, locators):
    """Record one exact reviewed workplace hypothesis idempotently."""
    boundary(connection)
    nomination = _nomination(run_id, origin_id, page, qualification_id, locators)
    binding, (identity, evidence, checksum) = _prepare(connection, nomination)
    with connection.transaction():
        _recheck(connection, nomination, binding)
        added = connection.execute('''INSERT INTO public.dentro_iaia_reviewed_allocation
            (candidate_id,run_id,origin_id,page,qualification_id,locators,rule_version,evidence,evidence_sha256)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (identity, *nomination[:4], Jsonb(locators), RULE_VERSION, Jsonb(evidence), checksum)).rowcount
        if _stored(connection, identity) != (*nomination, RULE_VERSION, evidence, checksum):
            raise ValueError('Immutable workplace hypothesis differs')
    return {'candidate_id': identity, 'rule_version': RULE_VERSION, 'evidence': evidence,
            'fact_approval': False, 'new_candidate': added}


def read(connection, candidate_id):
    """Recheck current source and cell authority before returning a saved hypothesis."""
    boundary(connection)
    _identity(candidate_id)
    with connection.transaction():
        row = _stored(connection, candidate_id)
    if row is None or row[5] != RULE_VERSION:
        raise ValueError('Unknown supported workplace hypothesis')
    nomination = _nomination(*row[:5])
    binding, (identity, evidence, checksum) = _prepare(connection, nomination)
    if (identity, evidence, checksum) != (candidate_id, row[6], row[7]):
        raise ValueError('Saved workplace hypothesis differs from current evidence')
    with connection.transaction():
        _recheck(connection, nomination, binding)
        if _stored(connection, identity) != row:
            raise StaleWork('Saved workplace hypothesis changed during verification')
    return {'candidate_id': identity, 'rule_version': RULE_VERSION, 'evidence': evidence, 'fact_approval': False}
