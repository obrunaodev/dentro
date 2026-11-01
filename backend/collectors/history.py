"""Discover official archives from observed links and stored contest candidates."""

import re
from datetime import date, datetime, timezone

from .banks import normalized
from .documents import enrich_observation, permitted_url


def _edition_year(item):
    explicit = item.get('edition_year')
    if type(explicit) is int and 1900 <= explicit <= 2100:
        return explicit
    text = item['title'] + ' ' + item.get('source_url', item.get('url', ''))
    years = [int(year) for year in re.findall(r'\b(?:19|20)\d{2}\b', text)]
    return max(years) if years else None


def _role_tokens(item):
    details = item.get('details')
    roles = details.get('it_roles', []) if details is not None else []
    text = normalized(' '.join(role['title'] for role in roles if isinstance(role, dict) and isinstance(role.get('title'), str)))
    terms = item.get('research_context', {}).get('role_terms', [])
    return {normalized(term) for term in terms if normalized(term) in text}


def history_candidates(focus, as_of):
    """Select observed same-institution editions and evidenced recent comparable contests."""
    if not isinstance(focus, dict) or not isinstance(as_of, date):
        raise ValueError('Invalid history candidates')
    stored = focus.get('history_candidates', [])
    if not isinstance(stored, list):
        raise ValueError('Invalid stored history candidates')
    same, similar = {}, {}
    identity = normalized(focus['institution'])
    cutoff = as_of.replace(year=as_of.year - 2, day=min(as_of.day, 28)) if as_of.month == 2 else as_of.replace(year=as_of.year - 2)
    for item in [focus] + stored:
        if not isinstance(item, dict) or any(not isinstance(item.get(key), str) for key in ('title', 'institution', 'source_url')):
            raise ValueError('Invalid historical reference')
        url = item['source_url']
        details, lifecycle = item.get('details'), item.get('lifecycle')
        if (details is not None and not isinstance(details, dict)
                or lifecycle is not None and not isinstance(lifecycle, dict)):
            raise ValueError('Invalid historical metadata')
        definition = item.get('source_definition')
        if definition is None and details is not None:
            definition = details.get('source_definition')
        if not isinstance(definition,dict):
            continue
        from .registry import register_history_target
        research = item.get('research_context', {})
        source = register_history_target(definition,research)
        origin = details.get('diary_origin') if details is not None else None
        parent = origin.get('act_url') if isinstance(origin,dict) else None
        if parent is not None and not permitted_url(source, parent):
            continue
        parent = parent if permitted_url(source,parent) else None
        authority_context = {'source_definition': definition,
            'source_authorities': item.get('source_authorities', []) + (details.get('source_authorities', []) if details else [])}
        if not permitted_url(source,url,parent,authority_context):
            continue
        year = _edition_year(item)
        if year is not None and year > as_of.year:
            continue
        candidate = {**item,'url':url,'edition_year':year,'discovered_from':parent,'history_source':source,
                     'source_authorities': authority_context['source_authorities']}
        if normalized(item['institution']) == identity:
            same[url] = {**candidate, 'relationship': 'same_contest'}
        else:
            exam = lifecycle.get('exam_date') if lifecycle is not None else None
            if (not isinstance(exam, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', exam)
                    or not cutoff.isoformat() <= exam <= as_of.isoformat()
                    or not _role_tokens(item) & _role_tokens(focus)):
                continue
            similar[url] = {**candidate, 'relationship': 'similar', 'exam_date': exam,
                            'similarity_status': 'candidate_requires_role_and_syllabus_review'}
    editions = sorted(same.values(), key=lambda item: item['edition_year'] or 0, reverse=True)[:3]
    return editions + sorted(similar.values(), key=lambda item: item['exam_date'], reverse=True)[:6]


def collect_history(focus, as_of=None, document_retry_after=None, linked_document_offsets=None,
                    discovery_cursors=None):
    """Archive official history documents linked to one focused catalog opportunity."""
    if not isinstance(focus, dict) or any(not isinstance(focus.get(key), str) or not focus[key] for key in ('id', 'title', 'institution', 'source_url')):
        raise ValueError('Focused opportunity requires id, title, institution and source_url')
    if as_of is not None and (not isinstance(as_of, date) or isinstance(as_of, datetime)):
        raise ValueError('History cutoff must be a calendar date')
    if linked_document_offsets is not None and not isinstance(linked_document_offsets, dict):
        raise ValueError('Invalid linked document offsets')
    if discovery_cursors is not None and not isinstance(discovery_cursors, dict):
        raise ValueError('Invalid discovery cursors')
    offsets = {} if linked_document_offsets is None else linked_document_offsets
    cursors = {} if discovery_cursors is None else discovery_cursors
    cutoff_date = date.today() if as_of is None else as_of
    candidates = history_candidates(focus, cutoff_date)
    observations = []
    for item in candidates:
        observation = enrich_observation(item['history_source'], {
            **item, 'focus_opportunity_id': focus['id'], 'published_at': None, 'page': None, 'excerpt': '',
            'selection_kind': 'historical_study_reference'}, document_retry_after,
            linked_document_offset=offsets.get(item['url'], 0), discovery_cursor=cursors.get(item['url']))
        kinds = {doc.get('kind') for doc in observation['documents'] if doc.get('pages')}
        observation['exam_availability'] = 'collected' if 'exam' in kinds else 'not_found_or_unavailable'
        observation['answer_key_availability'] = 'collected' if 'answer_key' in kinds else 'not_found_or_unavailable'
        observations.append(observation)
    complete = bool(observations) and all(
        not item['document_errors'] and not item['document_deferred'] and item['discovery_cursor'] is None
        and item['linked_document_batch']['next_offset'] == 0 for item in observations)
    for observation in observations:
        observation['source_definition'] = {**observation.get('source_definition', {}), 'role':'history'}
    return {'source': 'history', 'status': 'partial' if observations else 'failed',
            'checked_at': datetime.now(timezone.utc).isoformat(), 'url': focus['source_url'],
            'focus_opportunity_id': focus['id'], 'history_research_key':focus.get('history_research_key'), 'observations': observations,
            'requested_as_of': cutoff_date.isoformat(),
            'sweep_complete': complete,
            'document_batch': {'offset': 0, 'processed': len(observations), 'total_candidates': len(observations),
                               'next_offset': 0, 'deferred': sum(len(item['document_deferred']) for item in observations)},
            'requested_same_contest_editions': 3,
            'known_same_contest_editions': sum(item['relationship'] == 'same_contest' for item in observations),
            'exam_editions_collected': sum(item['exam_availability'] == 'collected' for item in observations),
            'same_contest_exam_editions_collected': sum(item['relationship'] == 'same_contest' and item['exam_availability'] == 'collected' for item in observations),
            'similar_exam_editions_collected': sum(item['relationship'] == 'similar' and item['exam_availability'] == 'collected' for item in observations),
            'limitation': 'Referências oficiais para estudo, separadas do catálogo de vagas. Até três edições conhecidas do órgão; similares com data de prova documentada nos últimos dois anos exigem revisão de cargo, banca e conteúdo. Datas têm indicação da fonte e se são previstas em edital. Ausência de prova pública ou falha de acesso é explícita; área privada de candidato não é acessada. Lotes pendentes continuam no próximo acionamento.'}
