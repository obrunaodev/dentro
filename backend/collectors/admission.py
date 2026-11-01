"""Resolve candidate metadata before expanding its official document collection."""
import importlib
import re

from .banks import normalized
from .catalog_scope import outside_catalog_window, excluded_observation, on_demand_document
from .registry import target


def candidate_decision(source, observation, now=None):
    """Exclude only explicit metadata; unknown candidates still receive minimal inspection."""
    if not isinstance(source, str) or not isinstance(observation, dict) or not isinstance(observation.get('url'), str):
        raise ValueError('Invalid candidate metadata')
    if source == 'history' or (target(source) or {}).get('role') == 'history':
        return {'action': 'inspect', 'reason': 'subscribed_history'}
    if outside_catalog_window(source, observation['url'], observation.get('title', ''), now=now):
        return {'action': 'exclude', 'reason': 'before_catalog_window'}
    if on_demand_document(source, observation['url'], observation.get('title', '')):
        return {'action': 'exclude', 'reason': 'historical_analysis_on_demand'}
    metadata = observation.get('contest_metadata')
    # A publication headline is not the latest status of its concurso. Only an explicitly
    # mapped contest record can retire work before fetching its current official page.
    if (not isinstance(metadata, dict) or not isinstance(metadata.get('notice_id'), str)
            or re.fullmatch(r'\d+/(?:19|20)\d{2}', metadata['notice_id']) is None):
        return {'action': 'inspect', 'reason': 'metadata_incomplete'}
    text = metadata.get('status_text', '')
    if not isinstance(text, str):
        raise ValueError('Invalid candidate status text')
    status = normalized(text)
    if re.fullmatch(r'(?:concurso\s+)?(?:cancelado|anulado)|autorizacao revogada', status):
        citation = {'source_url': observation['url'], 'page': None, 'passage': text}
        return {'action': 'exclude', 'reason': 'official_cancellation', 'evidence': text,
                'notice_id': metadata['notice_id'], 'source_url': observation['url'],
                'lifecycle': {'schedule_interrupted': True, 'cancellation_confirmed': True,
                              'interruption_evidence': [citation]}}
    module = 'backend.app.catalog_eligibility' if __package__.startswith('backend.') else 'app.catalog_eligibility'
    eligibility = importlib.import_module(module).catalog_eligibility
    facts = {'status': 'published', 'lifecycle': {}}
    if re.fullmatch(r'(?:concurso\s+)?(?:finalizado|encerrado)|resultado final homologado', status):
        facts['lifecycle']['finalization_confirmed'] = True
    elif re.fullmatch(r'inscricoes encerradas', status):
        facts['status'] = 'closed'
        facts['lifecycle']['registration_closed_confirmed'] = True
    else:
        return {'action': 'inspect', 'reason': 'current_status_requires_inspection'}
    decision = eligibility(facts, now)
    facts['lifecycle']['evidence'] = decision['evidence']
    citation = {'source_url': observation['url'], 'page': None, 'passage': text}
    if facts['lifecycle'].get('finalization_confirmed'):
        facts['lifecycle']['evidence']['finalization'] = [citation]
    else:
        facts['lifecycle']['evidence']['registration_deadline'] = [citation]
    return {'action': 'exclude' if not decision['eligible'] else 'inspect',
            'reason': decision['reason'], 'evidence': text, 'notice_id': metadata['notice_id'],
            'source_url': observation['url'], 'lifecycle': facts['lifecycle'],
            'status': facts['status']}


def admitted_observation(source, observation, now=None):
    """Preserve exclusion metadata while removing only automatic document expansion."""
    decision = candidate_decision(source, observation, now)
    if observation.get('retain_documents') is True and decision['reason'] not in ('official_final_homologation', 'official_cancellation'):
        decision = {**decision, 'action': 'inspect', 'reason': 'followed_contest'}
    if decision['action'] != 'exclude':
        result = {**observation, 'admission': decision}
        result.pop('scope_excluded', None)
        return result
    return {**excluded_observation(observation), 'scope_excluded': decision['reason'], 'admission': decision}


def inspected_decision(source, document, observation, now=None):
    """Stop expansion only for a single identifiable concurso on its official detail page."""
    if not isinstance(document, dict) or not isinstance(observation, dict):
        raise ValueError('Invalid inspected candidate')
    if (document.get('media_type') != 'text/html' or document['url'] != observation['url']
            or (target(source) or {}).get('role') in ('gazette', 'history') or source == 'history'):
        return None
    from .association import notice_references
    headings = '\n'.join(document.get('headings', []))
    identifiers = notice_references(headings)
    text = '\n'.join(page['text'] for page in document.get('pages', []))
    if len(identifiers) != 1 or set(notice_references(text)) != set(identifiers):
        return None
    module = 'backend.app' if __package__.startswith('backend.') else 'app'
    lifecycle = importlib.import_module(module + '.lifecycle').lifecycle_for_observation
    eligibility = importlib.import_module(module + '.catalog_eligibility').catalog_eligibility
    facts = lifecycle({'documents': []}, document, 'published', now=now)
    decision = eligibility({'status': 'published', 'lifecycle': facts}, now)
    if (decision['reason'] == 'registration_status_unknown' or decision['eligible']
            or observation.get('retain_documents') is True and decision['stage'] != 'finalized' and not decision['cancelled']):
        return None
    return {'action': 'exclude', 'reason': decision['reason'], 'notice_id': identifiers[0],
            'source_url': document['url'], 'lifecycle': facts}
