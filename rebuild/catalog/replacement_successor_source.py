"""Bind unchanged review geometry to one completed, explicitly selected daily handoff."""

from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from rebuild.evidence.source import _metadata_observation
from rebuild.extraction.queue import StaleWork, _identity
from rebuild.core.encoding import canonical, digest
from rebuild.listings.store import StalePage, route_fence
from rebuild.catalog.act_evidence import _origin
from rebuild.catalog.handoff_amendment_source import employer_attachment


def _schedule(route):
    return digest(canonical(['handoff', [route['source_key'], route['listing_key']]]))


def latest_successor(connection, route):
    """Select the exact latest settled observation for this reviewed route."""
    schedule = _schedule(route)
    row = connection.execute('''SELECT observation_day,result->>'scan_id'
        FROM public.dentro_iaia_source_recheck_observation
        WHERE schedule_key=%s ORDER BY observation_day DESC LIMIT 1''', (schedule,)).fetchone()
    if row is None or row[1] is None or row[1] == route['scan_id']:
        raise StaleWork('No successor daily handoff is available for this review')
    return {'schedule_key':schedule,'day':row[0].isoformat(),'scan_id':row[1]}


def _selected(connection, route, observation):
    scan,schedule,day = (observation[key] for key in ('scan_id','schedule_key','day'))
    _identity(scan)
    source,listing,generation = (route[key] for key in ('source_key','listing_key','route_generation'))
    if schedule != _schedule(route) or scan == route['scan_id']:
        raise StaleWork('The exact successor must belong to the reviewed daily route')
    # Settlement takes this same row lock before it writes the next observation.
    enrolled = connection.execute('''SELECT 1 FROM public.dentro_iaia_source_recheck_schedule
        WHERE schedule_key=%s AND kind='handoff'
          AND target=jsonb_build_object('source',%s::text,'listing',%s::text) FOR UPDATE''',
        (schedule,source,listing)).fetchone()
    if enrolled is None:
        raise StaleWork('The selected handoff has no exact daily enrollment')
    row = connection.execute('''SELECT s.inputs,s.input_revision,a.policy,a.active_inputs,o.result,o.recorded_at
        FROM public.dentro_iaia_source_recheck_observation o
        JOIN public.dentro_iaia_listing_scan s ON s.scan_id=o.result->>'scan_id'
        JOIN public.dentro_iaia_listing_route a USING (source_key,listing_key)
        JOIN public.dentro_iaia_discovery_frontier f USING (scan_id)
        WHERE o.schedule_key=%s AND o.observation_day=%s AND o.state='complete'
          AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_source_recheck_observation newer
                          WHERE newer.schedule_key=o.schedule_key AND newer.observation_day>o.observation_day)
          AND s.scan_id=%s AND (s.source_key,s.listing_key,s.route_generation)=(%s,%s,%s)
          AND o.result->>'status'='complete_supported_graph' AND s.terminal
          AND o.result->'next_page'=to_jsonb(s.next_page)
          AND f.frontier->'queue'='[]' AND f.frontier->'deferred'='[]'
          AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_listing_page p WHERE p.scan_id=s.scan_id
                          AND (p.discovery_evidence->'gaps' IS DISTINCT FROM '[]'::jsonb
                               OR jsonb_typeof(p.discovery_evidence->'receipt') IS DISTINCT FROM 'object'))''',
        (schedule,day,scan,source,listing,generation)).fetchone()
    if row is None:
        raise StaleWork('The pinned successor is no longer the latest completed daily handoff on this route')
    inputs,input_digest,policy,active,result,recorded_at = row
    route_fence(connection,source,listing,generation,inputs)
    revision = 1 + int(digest(canonical(['daily',schedule,day,active['revision']])),16)
    expected = dict(active,revision=revision)
    if (inputs != expected or inputs['adapter'] != 'handoff-v1' or input_digest != digest(canonical(inputs))
            or scan != digest(canonical([source,listing,input_digest,generation]))
            or tuple(result.get(key) for key in ('source','listing','route_generation')) != (source,listing,generation)):
        raise StaleWork('The pinned daily observation differs from its exact scheduled handoff')
    return inputs['handoff'],policy,recorded_at


def _version(connection, window, route, scan):
    provenance = window.provenance
    source,listing = (route[key] for key in ('source_key','listing_key'))
    try:
        version,_ = _metadata_observation(connection,source,listing,provenance['publication_id'],
                                          provenance['material_digest'],historical_scan=scan)
    except (StalePage,ValueError) as error:
        raise StaleWork('An exact reviewed document does not recur in the successor handoff') from error
    return version


def _rebind(connection, window, route, scan):
    version = _version(connection,window,route,scan)
    receipt,provenance = _origin(connection,version,window.source.origin_id,window.source.document_digest)
    return replace(window, context={**window.context,'scan_id':scan}, provenance=provenance,
                   source=replace(window.source,receipt_binding=receipt))


def successor_windows(connection, selection, employer, organizer, annex):
    """Verify the pinned daily scan and rebind only the three original page evidence windows."""
    route = employer.context
    observation = selection['observation']
    configuration,policy,recorded_at = _selected(connection,route,observation)
    if any((window.context['source_key'],window.context['listing_key'],window.context['route_generation'])
           != (route['source_key'],route['listing_key'],route['route_generation']) for window in (organizer,annex)):
        raise StaleWork('Reviewed amendments and annex do not share the approved handoff route')
    scan = observation['scan_id']
    documents = tuple(_rebind(connection,window,route,scan) for window in (employer,organizer,annex))
    return documents,configuration,policy,recorded_at


def successor_opening(connection, original, annex, opening, sources, selection, config, policy, recorded_at):
    """Prove the original PDF recurs, and the window covers both fresh source check dates."""
    route = annex.context
    source = sources['institution']
    version = _version(connection,original,route,route['scan_id'])
    old = original.provenance['current_receipt']
    matches = [item for item in version.attachments
               if (item.source_url,item.final_url,item.content_digest)
               == (old['source_url'],old['final_url'],old['document_digest'])]
    if len(matches)!=1:
        raise StaleWork('The exact official opening PDF does not recur in the successor handoff')
    attachment = matches[0]
    receipt = {'source_url':attachment.source_url,'document_digest':attachment.content_digest,
               'scan_id':version.scan_id,'receipt_page':attachment.receipt_page,
               'acquired_at':attachment.acquired_at.isoformat()}
    publication = original.provenance['publication_id']
    cited = employer_attachment(connection,receipt,publication,config['policy'],source,opening)
    lower,upper = config['window']
    checks = [datetime.fromisoformat(item['event_checked_at']) for item in sources.values()]
    dates = [item.astimezone(ZoneInfo('America/Sao_Paulo')).date().isoformat() for item in checks]
    received = [datetime.fromisoformat(item['received_at']) for item in sources.values()]
    original_times = [attachment.acquired_at,
                      datetime.fromisoformat(annex.provenance['current_receipt']['acquired_at'])]
    if any(not policy['effective_from'] <= lower <= day <= upper <= policy['effective_until'] for day in dates):
        raise StaleWork('The reviewed handoff window does not cover both successor source checks')
    if any(item>recorded_at for item in received) or any(not checks[0]<=item<=recorded_at for item in original_times):
        raise StaleWork('The completed successor does not contain all fresh attachment receipts')
    return {**selection,'opening':{**receipt,**cited,'material_digest':version.item_digest,
                                    'version_binding':version.binding_digest}}


def stable_review(evidence):
    """Retain all reviewed meaning and provenance except the expected receipt-dependent fields."""
    result = {key:value for key,value in evidence['result'].items() if key not in ('source_checked_at','citations')}
    result['citations'] = {name:{key:value for key,value in item.items() if key!='receipt_binding'}
                           for name,item in evidence['result']['citations'].items()}
    receipts = {'event_sha256','event_checked_at','event_checkpoint','receipt_checkpoint','received_at','root_receipt'}
    sources = {kind:{key:value for key,value in source.items() if key not in receipts}
               for kind,source in evidence['sources'].items()}
    return {**{key:value for key,value in evidence.items() if key not in ('renewal','route')},
            'result':result,'sources':sources,
            'route':{key:value for key,value in evidence['route'].items() if key!='scan_id'}}
