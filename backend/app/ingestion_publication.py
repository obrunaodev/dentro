"""Adapt verified v2 workspace decisions to the existing catalog and lifecycle contracts."""
import json
import time
from datetime import datetime, timezone

from .catalog_window import catalog_window, within_catalog_window
from .ingestion_lifecycle import currentness, _instant
from .ingestion_storage import encode


def projected_age(item, now=None):
    """Keep the original typed publication date independent of later fetch and amendment clocks."""
    original = item['details']['original_published_at']
    value = _instant(original).date().isoformat() if original is not None else None
    year = int(value[:4]) if value is not None else None
    age = {'publication_date': value, 'publication_year': year, 'date_precision': 'day' if value else 'unknown',
        'basis': 'verified_original_record', 'evidence': item['details']['identity_evidence']}
    valid = within_catalog_window(age, now)
    age.update(within_window=valid, reason='within_window' if valid else 'publication_date_unknown' if value is None
        else 'before_window' if value < catalog_window(now)['from_date'] else 'future_publication')
    return age


def refresh_projected_lifecycle(item, now=None):
    """Re-evaluate scoped roles and official events without reconstructing document histories."""
    from .lifecycle import _clock
    facts, clock = item['lifecycle'], _clock(now)
    decision = currentness(facts['workspace'], facts['roles'], facts['events'], complete_roles=False, now=clock)
    stage = decision['stage']
    public_stage = stage if stage in ('authorized', 'published', 'registration_open', 'registration_closed', 'finalized') else 'published'
    selected = {encode(proof) for proof in decision['evidence']}
    evidence = {name: [] for name in ('registration_opening', 'registration_deadline', 'exam_schedule', 'exam_completion', 'finalization')}
    values = {'registration_opening': set(), 'registration_deadline': set()}
    for event in facts['events']:
        if not any(encode(proof) in selected for proof in event['evidence']):
            continue
        if event['type'] in values:
            values[event['type']].add(_instant(event['value'], closing=event['type'] == 'registration_deadline').isoformat())
            evidence[event['type']].extend(event['evidence'])
        elif event['type'] == 'finalized':
            evidence['finalization'].extend(event['evidence'])
    dates = {name: next(iter(value)) if len(value) == 1 else None for name, value in values.items()}
    basis = {'authorized': 'official_authorization', 'registration_open': 'official_registration_dates',
        'registration_closed': 'official_registration_deadline', 'finalized': 'official_final_homologation'}.get(stage, 'official_opening_notice')
    return {**facts, 'stage': public_stage, 'basis': basis, 'as_of': clock.date().isoformat(), 'decision': decision,
        'registration_opens_at': dates['registration_opening'], 'registration_closes_at': dates['registration_deadline'],
        'registration_not_started': stage == 'published' and decision['inclusion'] == 'active',
        'finalization_confirmed': stage == 'finalized', 'cancellation_confirmed': stage == 'cancelled',
        'schedule_interrupted': stage in ('cancelled', 'suspended'), 'exam_date': None, 'exam_dates': [],
        'unknown_fields': decision['unknown_fields'], 'conflicts': ['official_events'] if decision['reason'] == 'conflicting_official_events' else [],
        'evidence': evidence, 'interruption_evidence': decision['evidence'] if stage in ('cancelled', 'suspended') else []}


def publish_workspace(db, workspace, decision, roles, events, clock):
    """Write catalog compatibility rows only inside a caller's v2 publication-fenced transaction."""
    from .ingestion_routes import capture_routes
    capture_routes(db, ['catalog-publication'], 'v2')
    previous = db.execute('SELECT payload,category FROM opportunities WHERE id=?', (workspace['id'],)).fetchone()
    eligible = decision['inclusion'] == 'active'
    retained = previous is not None and previous['category'] in ('confirmed', 'unconfirmed') and decision['inclusion'] == 'excluded'
    if not eligible and not retained:
        if previous is not None:
            db.execute("UPDATE opportunities SET category='review' WHERE id=?", (workspace['id'],))
            _store_record(db, workspace['id'], None)
        return
    if retained and not roles:
        roles = json.loads(previous['payload'])['lifecycle']['roles']
    item = _catalog_item(db, workspace, decision, roles, events, clock)
    category = 'unconfirmed' if workspace['kind'] == 'authorization' else 'confirmed'
    stored = encode(item)
    if previous is not None and previous['payload'] == stored and previous['category'] == category:
        return
    db.execute('''INSERT INTO opportunities VALUES (?,?,?) ON CONFLICT(id)
        DO UPDATE SET payload=excluded.payload,category=excluded.category''', (workspace['id'], stored, category))
    revision = db.execute('''INSERT INTO opportunity_versions(opportunity_id,payload,category,recorded_at) VALUES (?,?,?,?) RETURNING id''',
        (workspace['id'], stored, category, datetime.now(timezone.utc).isoformat())).fetchone()['id']
    public = {**item, 'category': category, 'revision': revision, 'history': [],
              'source_published_at': workspace['published_at'], 'source_location': {}}
    _store_record(db, workspace['id'], encode(public))


def _catalog_item(db, workspace, decision, roles, events, clock):
    selected = [role for role in roles if role['id'] in decision['role_ids'] or decision['inclusion'] == 'excluded' and role['is_it'] is True]
    states = sorted({place['state'] for role in selected for place in role['workplaces']})
    regimes = {role['regime'] for role in selected}
    regime = next(iter(regimes)) if len(regimes) == 1 else 'unknown'
    fields = ('kind', 'identity_state', 'original_published_at', 'institution_id', 'scope_verified', 'allocation_complete')
    facts = {'ingestion_version': 2, 'workspace': {field: workspace[field] for field in fields if field in workspace},
             'roles': roles, 'events': events}
    details = {**workspace['details'], 'ingestion_version': 2, 'workspace_id': workspace['id'],
        'institution_id': workspace['institution_id'], 'notice_id': workspace['notice_id'],
        'original_published_at': workspace['original_published_at'], 'identity_evidence': workspace['identity_evidence'],
        'it_roles': [{'title': role['title'], **role['evidence']['title'][0]} for role in selected]}
    item = {'id': workspace['id'], 'title': workspace['title'], 'institution': workspace['institution'],
        'jurisdiction': workspace['details']['geography']['jurisdiction'], 'status': 'authorized' if workspace['kind'] == 'authorization'
            else 'closed' if decision['inclusion'] == 'excluded' else 'published',
        'role_status': 'confirmed_it' if selected else 'unconfirmed', 'workplace': '/'.join(states) if states else None,
        'regime': regime, 'selection_kind': 'concurso', 'source_url': workspace['source_url'],
        'verification': 'automatic_evidence', 'evidence': {'currentness': decision['evidence']}, 'details': details,
        'lifecycle': facts, 'requires_review': False, 'observation_id': None}
    origin = db.execute('''SELECT p.observation_id,r.checked_at FROM workspace_publications p
        JOIN source_observations o ON o.rowid=p.observation_id JOIN source_runs r ON r.id=o.run_id
        WHERE p.workspace_id=? AND p.source_id=? ORDER BY p.observation_id DESC LIMIT 1''',
        (workspace['id'], workspace['identity_evidence']['source_id'])).fetchone()
    item['observation_id'] = origin['observation_id'] if origin is not None else None
    item['source_checked_at'] = origin['checked_at'] if origin is not None else None
    item['lifecycle'] = refresh_projected_lifecycle(item, clock)
    deadline = item['lifecycle']['registration_closes_at']
    item['registration_deadline'] = deadline[:10] if deadline is not None else None
    item['catalog_age'] = projected_age(item, clock)
    return item


def _store_record(db, workspace, payload):
    previous = db.execute('SELECT payload FROM catalog_records WHERE opportunity_id=?', (workspace,)).fetchone()
    if previous is not None and previous['payload'] == payload:
        return
    generation = db.execute('''INSERT INTO catalog_dirty VALUES (?,1,?) ON CONFLICT(opportunity_id)
        DO UPDATE SET generation=catalog_dirty.generation+1,updated_at=excluded.updated_at RETURNING generation''',
        (workspace, int(time.time()))).fetchone()['generation']
    db.execute('''INSERT INTO catalog_records VALUES (?,?,?,?) ON CONFLICT(opportunity_id)
        DO UPDATE SET generation=excluded.generation,payload=excluded.payload,updated_at=excluded.updated_at''',
        (workspace, generation, payload, int(time.time())))
    db.execute('UPDATE catalog_state SET revision=revision+1 WHERE id=1')
