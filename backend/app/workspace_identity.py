"""Admit identifiable concurso discoveries without treating them as confirmed opportunities."""
import hashlib
import re
from html import unescape
from datetime import datetime

from collectors.association import notice_references
from collectors.banks import normalized, public_url, publication_kind
from collectors.catalog_scope import outside_catalog_window
from collectors.transport import transport_url


def _issuer_and_notice(observation):
    details = observation.get('assessment', {}).get('details', {})
    institution = details.get('issuer', {}).get('name') if isinstance(details.get('issuer'), dict) else None
    institution = institution or observation.get('institution')
    unconfirmed = not isinstance(institution, str) or not institution.strip()
    definition = observation.get('source_definition', {})
    if unconfirmed and definition.get('role') == 'institution':
        institution = definition['label']
    declared = details.get('notice_id')
    identifiers = notice_references('Edital ' + declared) if isinstance(declared, str) else []
    if not identifiers:
        identifiers = notice_references(observation.get('title', ''))
    return institution, unconfirmed, identifiers[0] if len(identifiers) == 1 else None


def _before_discovery_window(notice, published):
    from .catalog_window import catalog_window
    cutoff = catalog_window()['from_date']
    if notice and int(notice.split('/')[-1]) < int(cutoff[:4]):
        return True
    if isinstance(published, str):
        for pattern in ('%Y-%m-%d', '%d/%m/%Y'):
            try:
                return datetime.strptime(published[:10], pattern).date().isoformat() < cutoff
            except ValueError:
                continue
    return False


def workspace_identity(source_id, observation):
    """Require official concurso evidence and keep unknown eligibility separate from admission."""
    if not isinstance(source_id, str) or not isinstance(observation, dict):
        raise ValueError('Invalid concurso discovery')
    if not public_url(observation.get('url')):
        raise ValueError('Invalid official discovery URL')
    if observation.get('admission', {}).get('action') == 'exclude' or observation.get('scope_excluded'):
        return None
    if observation.get('assessment', {}).get('lifecycle', {}).get('stage') in ('registration_closed', 'finalized'):
        return None
    title = observation.get('title', '')
    excerpt = observation.get('excerpt', '')
    if not isinstance(title, str) or not isinstance(excerpt, str):
        raise ValueError('Invalid concurso discovery text')
    title = unescape(re.sub('<[^>]+>', '', title))
    text = normalized(title + ' ' + re.sub('<[^>]+>', ' ', excerpt))
    if not re.search(r'\bconcurso(?:s)?\b', text) or re.search(r'processo seletivo simplificado|licitac|pregao|vagas? temporari[oa]s?|contratacao temporaria', text):
        return None
    if not re.search(r'\bconcursos? publicos?\b|\b(?:provimento|cargos?|empregos?|carreiras?|servidor\w*|magistratura|docentes?|professor\w*|juiz)\b', text):
        return None
    if outside_catalog_window(source_id, observation['url'], title):
        return None
    definition = observation.get('source_definition', {})
    if definition.get('role') == 'history':
        return None
    institution, institution_unconfirmed, notice = _issuer_and_notice(observation)
    if not isinstance(institution, str) or not institution.strip():
        return None
    if _before_discovery_window(notice, observation.get('published_at')):
        return None
    authorization = bool(re.search(r'\bautoriza\w*\b.{0,180}\bconcurso', text))
    later = publication_kind([], title) in ('later_act', 'amendment', 'exam', 'answer_key')
    if not authorization and re.search(r'convoca\w*|resultado final|homolog\w*|aprovad[oa]s?', normalized(excerpt)) and not re.search(r'abertura|inscricoes|provimento', normalized(excerpt)):
        later = True
    # Generic archives may contain many editions. They are inventory roots, not one concurso.
    if not notice and not authorization and not re.search(r'\bedital\b|\bconcurso publico\b.+\b20\d{2}\b', normalized(title)):
        return None
    identity = ('notice:' + normalized(institution) + ':' + notice if notice and not institution_unconfirmed else
                'publication:' + transport_url(observation.get('document_url') or observation['url']).split('#')[0])
    return {'identity_key': identity, 'id': 'discovered-' + hashlib.sha256(identity.encode()).hexdigest()[:24],
            'notice_id': notice, 'title': title, 'institution': institution,
            'institution_unconfirmed': institution_unconfirmed,
            'requires_existing': later,
            'status': 'authorized' if authorization else 'published' if notice else 'unknown',
            'source_url': observation['url'], 'published_at': observation.get('published_at'),
            'details': {'geography': observation.get('geography', definition.get('geography', {})),
                        'branch': definition.get('branch'), 'notice_id': notice},
            'eligibility': {'status': 'unconfirmed', 'unknown_fields': ['it_roles', 'workplace', 'regime', 'current_registration_status']}}
