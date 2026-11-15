"""Discover official follow-up documents after deferred PDF extraction, without broad web searches."""
import json
import os
from pathlib import Path
from datetime import datetime, timezone

from collectors.documents import discovered_links, permitted_url, eligible_followup
from collectors.text_links import text_links
from .assessment import ASSESSMENT_VERSION
from .job_queue import verify_lease
from .linked_resources import register_link, store_linked_resource, attachment_resource, normalized_resource_url
from .document_navigation import navigation_only_link
from .observation_inputs import observation_input, recheck_input


class PublicationLinkRejected(ValueError):
    """Reject a queued link whose stored publication no longer authorizes it."""


def scan_document_links(repo, job):
    """Resume link discovery independently from the transaction that stored the validated publication."""
    payload = job.get('payload')
    if not isinstance(payload, dict) or type(payload.get('observation_id')) is not int or not isinstance(payload.get('source_id'), str):
        raise ValueError('Invalid document link discovery job')
    with repo.connection() as db:
        verify_lease(db, job)
    observation = repo.observation(payload['observation_id'])
    if observation is None:
        return None
    from .collection import selected_publication_source
    if not selected_publication_source(repo, payload['source_id'], observation):
        return None
    count = schedule_document_links(repo, payload['source_id'], observation, observation['run_id'])
    return {'queued_document_links': count}


def schedule_document_links(repo, source_id, observation, run_id):
    """Queue only links admitted by the existing publisher and concurso authority rules."""
    if not isinstance(source_id, str) or not isinstance(observation, dict) or type(run_id) is not int:
        raise ValueError('Invalid extracted document origin')
    entries = repo.source_observations(run_id)
    origin = next(entry for entry in entries if entry['url'] == observation['url'])
    with repo.connection() as db:
        retained = observation_input(db, origin['id'], source_id)
    if retained is None or retained['run_id'] != run_id:
        raise ValueError('Document link origin does not match its source run')
    origin = {**json.loads(retained['payload']), 'id': retained['id'], 'run_id': run_id}
    if not _admission_allows_links(origin):
        return 0
    context = {**origin, 'source_authorities': list(origin.get('source_authorities', []))}
    with repo.connection() as db:
        checked_at = db.execute('SELECT checked_at FROM source_runs WHERE id=?', (run_id,)).fetchone()['checked_at']
    refresh_after = int(datetime.fromisoformat(checked_at.replace('Z', '+00:00')).timestamp())
    count = 0
    for document in origin.get('documents', []):
        if (document.get('status') != 'extracted' or document.get('relationship') == 'unassociated'
                or document.get('media_type') == 'application/pdf' and not document.get('validation_policy')):
            continue
        literals = [{**link, 'page': page['page']} for page in document['pages'] for link in text_links(page['text'])]
        linked, _, related = discovered_links(source_id, document['url'],
            [(link['url'], link['evidence']) for link in literals], {**context, 'literal_links': literals})
        for link in [*linked, *related, *document.get('linked_documents', []), *document.get('related_pages', [])]:
            if navigation_only_link(document, link['url']):
                continue
            if link['url'] in {entry['url'] for entry in origin.get('documents', [])}:
                continue
            if not eligible_followup(source_id, document['url'], link['url'], link.get('label', ''), context):
                continue
            count += register_link(repo, source_id, origin, document['url'], link['url'], refresh_after=refresh_after,
                                   observation_token=retained['storage_token'])
    return count


def collect_document_link(repo, job):
    """Download an observed official child and feed it back into the normal extraction registry."""
    payload = job.get('payload')
    if (not isinstance(payload, dict) or type(payload.get('observation_id')) is not int
            or not isinstance(payload.get('source_id'), str) or not isinstance(payload.get('url'), str)
            or not isinstance(payload.get('discovered_from'), str)):
        raise ValueError('Invalid deferred document link job')
    context = _link_context(repo, payload, job)
    if context is None:
        return None
    observation, checked_at, token = context
    from .fetch_recovery import fetch_document
    document = fetch_document(repo, job, observation)
    document['downloaded_at'] = datetime.now(timezone.utc).isoformat()
    if 'resource_key' in payload:
        store_linked_resource(repo, job, document)
        return {'downloaded': 1}
    return _attach_document(repo, job, payload, observation, checked_at, document, token)


def attach_document_link(repo, job):
    """Associate shared content only after rechecking this publication's own authority chain."""
    payload, document = attachment_resource(repo, job)
    context = _link_context(repo, payload, job)
    if context is None:
        return None
    observation, checked_at, token = context
    return _attach_document(repo, job, payload, observation, checked_at, document, token)


def _link_context(repo, payload, job):
    with repo.connection() as db:
        verify_lease(db, job)
        row = observation_input(db, payload['observation_id'])
    if row is None:
        return None
    observation = json.loads(row['payload'])
    from .collection import selected_publication_source
    if not selected_publication_source(repo, payload['source_id'], observation):
        return None
    if not _admission_allows_links(observation):
        return None
    if row['source_id'] != payload['source_id']:
        raise ValueError('Deferred document source does not match its stored origin')
    root = observation.get('document_url', observation['url'])
    if (normalized_resource_url(payload['url']) == normalized_resource_url(root)
            and payload['discovered_from'] == observation['url']
            and permitted_url(payload['source_id'], root, context=observation)):
        observation['source_authorities'] = list(observation.get('source_authorities', []))
        return observation, row['checked_at'], row['storage_token']
    parent = next((doc for doc in observation.get('documents', []) if doc['url'] == payload['discovered_from']), None)
    if (parent is None or parent.get('status') != 'extracted'
            or parent.get('media_type') == 'application/pdf' and not parent.get('validation_policy')):
        raise ValueError('Deferred document parent was not validated')
    if navigation_only_link(parent, payload['url']):
        raise PublicationLinkRejected('Deferred link belongs only to global site navigation')
    observation['source_authorities'] = list(observation.get('source_authorities', []))
    literals = [{**link, 'page': page['page']} for page in parent['pages'] for link in text_links(page['text'])]
    linked, _, related = discovered_links(payload['source_id'], parent['url'],
        [(link['url'], link['evidence']) for link in literals], {**observation, 'literal_links': literals})
    observed = [*linked, *related, *parent.get('linked_documents', []), *parent.get('related_pages', [])]
    if (normalized_resource_url(payload['url']) not in {normalized_resource_url(link['url']) for link in observed}
            or not permitted_url(payload['source_id'], payload['url'], context=observation)):
        raise PublicationLinkRejected('Deferred document has no authorized publication chain')
    label = next(link.get('label', '') for link in observed
                 if normalized_resource_url(link['url']) == normalized_resource_url(payload['url']))
    if not eligible_followup(payload['source_id'], parent['url'], payload['url'], label, observation):
        return None
    return observation, row['checked_at'], row['storage_token']


def _attach_document(repo, job, payload, observation, checked_at, document, token=None):
    if normalized_resource_url(document['url']) != normalized_resource_url(payload['url']):
        from .fetch_recovery import authorized_recovery
        archive = os.environ.get('DENTRO_SOURCE_ARCHIVE', str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive'))
        if not authorized_recovery(payload['source_id'], document, payload['url'], observation, archive):
            raise PublicationLinkRejected('Replacement has no verified authority and identity for this publication')
        with repo.connection() as db:
            verify_lease(db, job)
            recheck_input(db, token, payload['observation_id'], payload['source_id'])
            # Resolve only this origin's inventory alias after its independent authority check.
            db.execute('''UPDATE workspace_documents SET archive_key=? WHERE url=? AND workspace_id IN
                (SELECT workspace_id FROM workspace_publications WHERE source_id=? AND url=?)''',
                (document['archive_key'], payload['url'], payload['source_id'], observation['url']))
    # Rebuild child permissions in this origin's context; a shared fetch cannot donate approvals.
    proofs = [(proof['url'], proof['evidence']) for proof in document.get('source_authorities', [])
              if proof.get('discovered_from') == document['url']]
    children = [*document.get('linked_documents', []), *document.get('related_pages', [])]
    links = [*proofs, *((link['url'], link.get('label', '')) for link in children),
             *((link['url'], link['evidence']) for link in document.get('literal_links', []))]
    linked, banks, related = discovered_links(payload['source_id'], document['url'], links, observation)
    document = {**document, 'source_authorities': list(observation['source_authorities']),
                'linked_documents': linked, 'bank_links': banks, 'related_pages': related}
    document['discovered_from'] = payload['discovered_from']
    from collectors.association import document_association
    association = document_association(document, observation)
    if association is not None and association['status'] != 'matched_notice':
        document['relationship'] = 'unassociated'
    observation['documents'] = [doc for doc in observation.get('documents', []) if doc['url'] != document['url']] + [document]
    root_download = normalized_resource_url(payload['url']) == normalized_resource_url(observation.get('document_url', observation['url']))
    if root_download:
        # Child discovery now has durable jobs, so the inline download cursor must not stay pending.
        observation['discovery_cursor'] = None
        observation['linked_document_batch'] = {'next_offset': 0}
    from collectors.admission import inspected_decision
    admission = inspected_decision(payload['source_id'], document, observation)
    if admission is not None:
        observation['admission'] = admission
    run_id = repo.record_source_run(payload['source_id'], {'source': payload['source_id'], 'status': 'partial',
        'checked_at': checked_at, 'collection_mode': 'reclassification',
        'download_handoff': root_download, 'downloaded_at': document.get('downloaded_at', checked_at),
        'reclassified_observation_id': payload['observation_id'], 'target_version': ASSESSMENT_VERSION,
        'extraction_archive_key': document['archive_key'], 'observations': [observation]}, job_lease=job,
        observation_token=token)
    return {'downloaded': 1, 'run_id': run_id}


def _admission_allows_links(observation):
    decision = observation.get('admission', {})
    return (decision.get('action') != 'exclude' or observation.get('retain_documents') is True
            and decision.get('reason') not in ('official_final_homologation', 'official_cancellation'))
