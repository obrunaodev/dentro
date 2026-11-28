"""Expose one authenticated current lifecycle card per synchronized contest."""

import re
import unicodedata

from fastapi import APIRouter, Request

from rebuild.catalog.availability_wire import matches_opening, validate_evidence as validate_availability
from rebuild.catalog.catalog_browse import official_catalog_scope, preview_enabled, require_reference_reader
from rebuild.catalog.database import connect
from rebuild.catalog.lifecycle_preferences import lotation_match, preference_match
from rebuild.catalog.lifecycle_wire import VERSION, validate_payload
from rebuild.catalog.official_documents import readable
from rebuild.catalog.official_reader import reader_enabled
from rebuild.accounts.router import response
from rebuild.events.act_snapshots_evidence import IT_STATUSES, LIFECYCLES, act_key, effective_lifecycle
from rebuild.catalog.reference_preview import _page_parameters
from rebuild.delivery.contract import ContractError, digest


router = APIRouter()
_PAGE = '''WITH latest AS (
    SELECT DISTINCT ON (contest_id) contest_id,revision,payload_digest,payload,message_id,synchronized_at
    FROM public.dentro_app_official_lifecycle_revision
    WHERE contest_id > %s ORDER BY contest_id,revision DESC
), page AS (
    SELECT latest.*, CASE WHEN availability.state='ongoing'
        AND latest.payload->>'lifecycle' NOT IN ('cancelled','finalized','suspended')
        THEN availability.observation END AS availability_observation
    FROM latest LEFT JOIN public.dentro_app_official_availability availability USING (contest_id)
    WHERE (payload->>'lifecycle' IN ('cancelled','finalized'))=%s
      AND (payload->>'lifecycle' IN ('cancelled','finalized') OR availability.state IS DISTINCT FROM 'withheld')
      AND NOT (
        NOT (latest.payload->'acts' @> '[{"lifecycle":"edital_published"}]'::jsonb)
        AND EXISTS (
          SELECT 1 FROM jsonb_array_elements(latest.payload->'acts') act
          JOIN public.dentro_app_collective_authorization member ON member.identity=act->'identity'
          WHERE member.parent_id<>latest.contest_id AND act->>'lifecycle'='authorized'
        )
      )
    /* national_filters */ ORDER BY contest_id LIMIT %s
)
SELECT CASE WHEN lane.blocked_through > lane.cursor THEN FALSE
            WHEN p.contest_id IS NULL THEN TRUE
            ELSE COALESCE(inbox.sequence <= lane.cursor,FALSE) END,
    p.contest_id,p.revision,p.payload_digest,p.payload,p.synchronized_at,
    inbox.ack->>'schema_version',opening.offering_id,p.availability_observation,
    COALESCE(members.statuses,'[]'::jsonb)
FROM (VALUES (1)) AS singleton
LEFT JOIN public.dentro_app_transfer_lane lane ON lane.stream='iaia-events'
LEFT JOIN page p ON TRUE
LEFT JOIN public.dentro_app_transfer_inbox inbox ON inbox.message_id=p.message_id
LEFT JOIN LATERAL (
    SELECT candidate.offering_id
    FROM public.dentro_app_official_catalog_projection candidate
    JOIN public.dentro_app_official_catalog_revision rev
      ON (rev.contest_id,rev.revision)=(candidate.contest_id,candidate.reference_revision)
    WHERE candidate.contest_id=p.contest_id AND candidate.withdrawal_revision IS NULL
      AND rev.payload->>'variant'='reference'
    ORDER BY candidate.offering_id LIMIT 1
) opening ON TRUE
LEFT JOIN LATERAL (
    SELECT jsonb_agg(jsonb_build_object('authorization', member.identity,
              'beneficiary', current.payload->'beneficiary', 'lifecycle', current.payload->'lifecycle')
              ORDER BY member.act_key) AS statuses
    FROM public.dentro_app_collective_authorization member
    LEFT JOIN LATERAL (
        SELECT latest.payload FROM public.dentro_app_official_lifecycle_revision latest
        WHERE latest.contest_id=(
            SELECT candidate.contest_id FROM public.dentro_app_official_lifecycle_revision candidate
            WHERE candidate.payload->'acts' @> jsonb_build_array(
                jsonb_build_object('identity', member.identity, 'lifecycle', 'authorized'))
            ORDER BY candidate.contest_id,candidate.revision DESC LIMIT 1
        )
        ORDER BY latest.revision DESC LIMIT 1
    ) current ON TRUE
    WHERE member.parent_id=p.contest_id
) members ON TRUE
ORDER BY p.contest_id'''


def _national_filters(query):
    clauses, args = [], []
    for key, field, options in [('etapa', 'lifecycle', (*LIFECYCLES, 'verification_pending')),
                                ('ti', 'it_status', IT_STATUSES)]:
        if key in query:
            if query.getlist(key) != [query[key]] or query[key] not in options:
                raise ContractError('Invalid national catalog filter')
            clauses.append(f"AND payload->>'{field}'=%s")
            args.append(query[key])
    if 'q' in query:
        text = query['q']
        if query.getlist('q') != [text] or not 1 <= len(text) <= 120 or not text.isprintable():
            raise ContractError('Invalid national catalog search')
        words = ''.join(c for c in unicodedata.normalize('NFD', text.casefold()) if not unicodedata.combining(c)).split()
        # Only institution, identifiers, public act kinds and role titles are searchable.
        clauses.append("""AND NOT EXISTS (SELECT 1 FROM unnest(%s::text[]) AS terms(word)
            WHERE strpos(translate(lower(concat_ws(' ',payload->'beneficiary'->>'name',
            jsonb_path_query_array(payload,'$.acts[*].identity.identifier')::text,
            jsonb_path_query_array(payload,'$.acts[*].identity.kind')::text,
            jsonb_path_query_array(payload,'$.acts[*].facts.history_it[*].role_title')::text)),
            'áàâãäéèêëíìîïóòôõöúùûüç','aaaaaeeeeiiiiooooouuuuc'),word)=0)""")
        args.append(words)
    return ' '.join(clauses), args


def _historical_it(acts):
    citations = {(row['exam_year'], row['role_title'], row['source_url'])
                 for act in acts for row in act['facts'].get('history_it', ())}
    return [{'role_title': title, 'exam_year': year, 'source_url': source}
            for year, title, source in sorted(citations, key=lambda row: (-row[0], row[1].casefold(), row[2]))]


def _present(row, preferences, territories, *, all_areas, cities=(), nationwide=False):
    _, contest, revision, fingerprint, payload, synchronized, version, offering, observation, members = row
    validate_payload(payload)
    if (payload['contest_id'] != str(contest) or payload['revision'] != revision
            or digest(payload) != fingerprint or version != VERSION):
        raise ContractError('Lifecycle snapshot does not match the stored revision')
    match, pending = preference_match(payload, preferences, territories=territories, all_areas=all_areas,
                                      nationwide=nationwide)
    if match == 'excluded':
        return None
    location = None
    if cities:
        location = lotation_match(payload, cities, career_filtered=not all_areas and bool(preferences['careers']))
        if location != 'confirmed':
            return None
    show_reader = reader_enabled()
    history = [{'act_id': act_key(act['identity']), 'kind': act['identity']['kind'],
                'identifier': act['identity']['identifier'],
                **({'reader': True} if show_reader and readable(act) else {}),
                'stage': effective_lifecycle(act), 'published_on': act['published_on'], 'source_url': act['source']['url']}
               for act in sorted(payload['acts'], key=lambda act: act['published_on'], reverse=True)]
    availability = None
    organizer = next((act['facts']['organizer'] | {'source_url': act['source']['url']}
                      for act in reversed(payload['acts']) if 'organizer' in act['facts']), None)
    if observation is not None and validate_availability(observation)['state'] == 'ongoing' and any(
            matches_opening(act, observation) for act in payload['acts']):
        availability = {'observed_on': observation['observed_on'],
                        'source_url': observation['observation_source']['url']}
    findings = {act_key(item['authorization']):item for act in payload['acts']
                for item in act['facts'].get('collective_authorization_evidence', ())}
    members = [member | {'evidence':findings.get(act_key(member['authorization']))} for member in members]
    coverage = next((act['facts']['role_homologation'] for act in payload['acts']
                     if 'role_homologation' in act['facts']), None)
    return {'role_homologation': coverage, 'lotation_match': location,
            'contest_id': str(contest), 'revision': revision, 'institution': payload['beneficiary']['name'],
            'lifecycle': payload['lifecycle'], 'authorization_members': members, 'acts': history, 'pending': pending, 'match': match,
            'selection_eligible': False, 'availability': availability,
            'history_it': _historical_it(payload['acts']), 'it_status': payload['it_status'], 'organizer': organizer,
            'synchronized_at': synchronized.isoformat(), 'offering_id': str(offering) if offering else None}


@router.get('/api/catalog/lotacoes')
def workplace_options(request: Request):
    """List IBGE locations for the catalog's lotação selector."""
    if not preview_enabled():
        return response({'error': 'lifecycle_unavailable'}, 404)
    pairs = request.query_params.multi_items()
    if pairs and (len(pairs) != 1 or pairs[0][0] != 'uf' or not re.fullmatch(r'[0-9]{2}', pairs[0][1])):
        return response({'error': 'invalid_workplace_uf'}, 400)
    with connect('vps') as connection:
        require_reference_reader(connection, request)
        if pairs:
            rows = connection.execute("""SELECT ibge_code,name FROM dentro_app_preference_geography
                WHERE level='locality' AND parent_id=%s ORDER BY name,ibge_code LIMIT 1000""",
                ('ibge:uf:' + pairs[0][1],)).fetchall()
        else:
            rows = connection.execute("""SELECT ibge_code,name FROM dentro_app_preference_geography
                WHERE level='uf' ORDER BY name LIMIT 27""").fetchall()
    return response({'items': [{'id': code, 'name': name} for code, name in rows]})


@router.get('/api/catalog/concursos')
def current_contests(request: Request):
    """Read bounded current or terminal snapshots using the requesting account's saved filters."""
    if not preview_enabled():
        return response({'error': 'lifecycle_unavailable'}, 404)
    with connect('vps') as connection:
        preferences, territories, scope = official_catalog_scope(connection, request)
        try:
            query = request.query_params
            for key, values in (('history', ('0', '1')), ('area', ('ti', 'todas'))):
                if len(query.getlist(key)) > 1 or query.get(key, values[0]) not in values:
                    raise ContractError('Invalid lifecycle page mode')
            cities = query['lotacao'].split(',') if 'lotacao' in query else []
            if (len(query.getlist('lotacao')) > 1 or len(cities) > 3 or len(cities) != len(set(cities))
                    or any(not re.fullmatch(r'[0-9]{7}', city) for city in cities)
                    or cities and connection.execute("""SELECT count(*) FROM dentro_app_preference_geography
                        WHERE level='locality' AND ibge_code=ANY(%s)""", (cities,)).fetchone()[0] != len(cities)):
                raise ContractError('Invalid workplace municipality')
            known = {'history', 'area', 'lotacao', 'abrangencia'}
            clauses, args = '', []
            if scope == 'nationwide':
                known.update(('q','ti','etapa'))
                clauses, args = _national_filters(query)
            page_query = type(query)([(key, value) for key, value in query.multi_items() if key not in known])
            after, limit = _page_parameters(page_query)
        except ContractError:
            return response({'error': 'invalid_page'}, 400)
        history = query.get('history') == '1'
        all_areas = territories is not None and (not history or scope == 'nationwide') and query.get('area') == 'todas'
        rows = connection.execute(_PAGE.replace('/* national_filters */', clauses), (after, history, *args, limit + 1)).fetchall()
    if not all(row[0] for row in rows):
        return response({'error': 'catalog_sync_pending'}, 503)
    try:
        items = [_present(row, preferences, territories, all_areas=all_areas, cities=cities, nationwide=scope == 'nationwide')
                 for row in rows[:limit] if row[1] is not None]
    except ContractError:
        return response({'error': 'lifecycle_invalid'}, 503)
    cursor = str(rows[limit - 1][1]) if len(rows) > limit else None
    return response({'items': [item for item in items if item is not None], 'next_cursor': cursor, 'limit': limit,
                     'scope': scope})
