"""Separate administrator confirmation of publisher authority from engineering extraction readiness."""
import json
from datetime import datetime, timezone

from collectors.banks import public_url
from collectors.registry import validate_source
from .source_registry import SourceRegistry
from .ingestion_authority import publisher_scope
from .source_validation import VALIDATOR_VERSION


class ReviewConflict(ValueError):
    """Require an administrator to reread evidence changed by another reviewer or worker."""


def review_page(repo, authority='pending', validation='all', after=None, query='', limit=30):
    """Page publisher candidates and technical results without hiding later discoveries."""
    if authority not in ('pending', 'approved', 'rejected', 'all') or validation not in ('all', 'sample_validated', 'navigation_validated', 'unsupported', 'needs_ocr', 'blocked', 'document_only'):
        raise ValueError('Invalid source review filter')
    if type(limit) is not int or not 1 <= limit <= 100 or not isinstance(query, str) or len(query) > 160 or after is not None and not isinstance(after, str):
        raise ValueError('Invalid source review page')
    clauses, params = ['1=1'], []
    if authority != 'all':
        clauses.append('authority_status=?'); params.append(authority)
    if after is not None:
        clauses.append('id>?'); params.append(after)
    if query:
        clauses.append("(LOWER(payload) LIKE ? OR municipality_id IN (SELECT id FROM registry_territories WHERE kind='municipal' AND LOWER(payload) LIKE ?))")
        term = '%' + query.lower() + '%'
        params.extend([term, term])
    with repo.connection() as db:
        if validation != 'all':
            clauses.append(repo._json_field(db, 'payload', 'protocol_validation', 'status') + '=?'); params.append(validation)
        rows = db.execute('SELECT id,payload,revision,authority_status FROM registry_sources WHERE ' + ' AND '.join(clauses) + ' ORDER BY id LIMIT ?', (*params, limit + 1)).fetchall()
        summary = [dict(row) for row in db.execute('SELECT authority_status,COUNT(*) AS count FROM registry_sources GROUP BY authority_status')]
        territories = {row['id']: json.loads(row['payload']) for row in db.execute('SELECT id,payload FROM registry_territories')}
    items = [{**json.loads(row['payload']), 'revision': row['revision'], 'authority_status': row['authority_status']} for row in rows[:limit]]
    for item in items:
        geo = item['geography']
        city = territories.get(geo['municipality_id']) if geo['municipality_id'] else None
        item['location_name'] = (city['name'] + ' · ' if city else '') + (geo['state'] if geo['state'] else 'Abrangência federal')
        item['collector_ready'] = item['authority_status'] in ('seeded', 'approved') and item['definition'] is not None
    return {'items': items, 'summary': summary, 'next_cursor': rows[limit - 1]['id'] if len(rows) > limit else None}


def decide_source(repo, source_id, expected_revision, decision, actor):
    """Record a reasoned authority decision and activate only a currently validated mapping."""
    required = {'action', 'note', 'institution', 'identity_confirmed', 'evidence_url', 'jurisdiction', 'branch', 'state', 'municipality_id'}
    if not isinstance(decision, dict) or not required <= decision.keys() or not isinstance(actor, dict) or not {'id', 'username'} <= actor.keys():
        raise ValueError('Incomplete source decision')
    registry = SourceRegistry(repo)
    entry = registry.get(source_id)
    if entry is None:
        raise LookupError('Fonte não encontrada.')
    if entry['revision'] != expected_revision:
        raise ReviewConflict('A fonte mudou. Feche a revisão, atualize a lista e abra a fonte novamente antes de confirmar.')
    if decision['action'] not in ('approve', 'reject') or not decision['note'].strip():
        raise ValueError('Explique a decisão sobre a fonte.')
    if decision['action'] == 'approve':
        _confirm_identity(repo, entry, decision)
        entry['authority_status'] = 'approved'
        validation = entry.get('protocol_validation', {})
        entry['definition'] = None
        if validation.get('status') in ('sample_validated', 'navigation_validated') and validation.get('validator_version') == VALIDATOR_VERSION:
            proposal = {**entry['proposed_definition'], 'geography': entry['geography'], 'jurisdiction': entry['jurisdiction'],
                        'branch': entry['branch'], 'label': entry['label']}
            entry['definition'] = validate_source(proposal)
    else:
        entry.update(authority_status='rejected', definition=None)
    entry['authority_review'] = {'reviewer_id': actor['id'], 'reviewer': actor['username'], 'note': decision['note'],
                               'evidence_url': decision.get('evidence_url'), 'reviewed_at': datetime.now(timezone.utc).isoformat(),
                               'verified_institution': decision['institution'].strip(),
                               'verified_namespace': entry['url'], 'verified_scope': publisher_scope(entry)}
    try:
        registry.revise(entry, expected_revision, 'authority_' + decision['action'])
    except ValueError as exc:
        if registry.get(source_id)['revision'] != expected_revision:
            raise ReviewConflict('A fonte mudou durante a revisão. Feche a revisão, atualize a lista e abra a fonte novamente.') from exc
        raise
    if entry['authority_status'] == 'approved' and entry['definition'] is None:
        with repo.connection() as db:
            db.execute('''INSERT INTO source_validation_tasks(source_id,next_check_at) VALUES (?,0)
                ON CONFLICT(source_id) DO UPDATE SET next_check_at=0''', (source_id,))
    return registry.get(source_id)


def _confirm_identity(repo, entry, decision):
    if not decision['identity_confirmed'] or not public_url(decision['evidence_url']) or not decision['institution'].strip():
        raise ValueError('Confira a instituição, a localização e o link que comprova a publicação oficial.')
    scope, state, city, branch = (decision[key] for key in ('jurisdiction', 'state', 'municipality_id', 'branch'))
    if scope not in ('federal', 'state', 'municipal') or branch not in ('executive', 'legislative', 'judiciary', 'independent'):
        raise ValueError('Esfera ou poder inválido.')
    if scope == 'municipal' and branch == 'judiciary':
        raise ValueError('Não há Poder Judiciário municipal.')
    with repo.connection() as db:
        if scope != 'federal' or state:
            if not db.execute("SELECT 1 FROM registry_territories WHERE kind='state' AND state=?", (state,)).fetchone():
                raise ValueError('Estado não identificado no diretório.')
        if scope == 'municipal' and not db.execute("SELECT 1 FROM registry_territories WHERE kind='municipal' AND id=? AND state=?", (city, state)).fetchone():
            raise ValueError('Município não pertence ao estado informado.')
    entry.update(label=decision['institution'].strip(), jurisdiction=scope, branch=branch,
                 geography={'jurisdiction': scope, 'state': state, 'municipality_id': city if scope == 'municipal' else None})
