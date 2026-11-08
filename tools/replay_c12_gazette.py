"""Index a captured gazette into an existing isolated C12 processing replay."""
import base64
import gzip
import hashlib
import json

from app.ingestion_authority import publisher_scope
from app.ingestion_discovery import retain_record
from app.ingestion_gazette import register_edition, schedule_edition
from app.ingestion_registry import validate_reader_result
from app.ingestion_resources import register_resource, record_version
from app.ingestion_routes import set_route
from app.ingestion_storage import transaction
from app.worker import process_job
from collectors.protocols import parse_json
from collectors.registry import validate_source
from collectors.sources import archive_response


def attach_gazette(replay, case, root):
    """Index an original official PDF using a simulated approved gazette reader."""
    settings = case['gazette']
    capture = json.loads((root / settings['pdf_capture']).read_text())
    body = gzip.decompress(base64.b64decode(capture['body']))
    replay.assertEqual(hashlib.sha256(body).hexdigest(), capture['sha256'])
    parent = replay.registry.get(replay.source)
    entry = {k: v for k, v in parent.items() if k not in ('revision', 'next_check_at', 'reader', 'definition', 'authority_review')}
    entry.update(id='c12-gazette', kind='gazette', label='Official gazette fixture',
                 url='https://diariolegislativo.almg.gov.br/', provenance_url=capture['url'])
    replay.assertTrue(replay.registry.discover(entry))
    entry = replay.registry.get('c12-gazette')
    definition = {**parent['definition'], 'label':'Official gazette fixture',
                  'url':'https://diariolegislativo.almg.gov.br/listing', 'adapter':'json', 'role':'gazette',
                  'config': {'fields': {'title':'title','url':'url','published_at':'date'},
                             'items_path':'items','record_mapping':{'id_path':'id','kind':'publication','end_path':'end'},
                             'act_boundary':{k: settings[k] for k in ('start_pattern','end_pattern','issuer_pattern')}}}
    for key in ('id', 'allowed_hosts', 'path_prefix'):
        definition.pop(key, None)
    entry.update(authority_status='approved', definition=definition,
                 authority_review={'reviewer_id':1,'evidence_url':entry['url'], 'verified_namespace':entry['url'],
                                   'verified_scope':publisher_scope(entry)})
    replay.registry.revise(entry, entry['revision'], 'isolated official gazette recipe')
    entry = replay.registry.get(entry['id'])
    with transaction(replay.repo) as db:
        validate_reader_result(db, entry, {'status':'sample_validated','enumeration_verified':True})
    set_route(replay.repo, 'source:' + entry['id'], 'v2', 0, {'reason':'isolated gazette replay'})
    listing = json.dumps({'items':[{'id':'edition-1','title':'Official gazette',
                                   'url':capture['url'],'date':settings['date']}], 'end':True}).encode()
    digest = hashlib.sha256(listing).hexdigest()
    archive = archive_response('c12_gazette_listing', listing, digest)
    rows, _ = parse_json(listing, validate_source(entry['definition']), entry['definition']['url'])
    record = {**rows[0], 'listing_evidence':{'url':entry['definition']['url'],'sha256':digest,'archive_key':archive}}
    with transaction(replay.repo) as db:
        retain_record(db, entry['id'], record)
    resource = register_resource(replay.repo, entry['id'], capture['url'])
    key = archive_response('c12_gazette_pdf', body, capture['sha256'])
    record_version(replay.repo, resource, {'url':capture['url'],'sha256':capture['sha256'],'archive_key':key,'media_type':'application/pdf'})
    index = register_edition(replay.repo, entry['id'], record['record_key'], resource, 1, 'fixture')
    schedule_edition(replay.repo, index)
    job = replay.queue.claim(['ingestion_gazette'])
    replay.assertIsNotNone(job)
    replay.assertNotIn(process_job(replay.repo,replay.queue,job,replay.snapshot), ('retry','dead','failed'))
    for _ in range(64):
        job = replay.queue.claim(['ingestion_admission','ingestion_materialize','ingestion_reconcile','ingestion_facts'])
        if job is None:
            break
        outcome = process_job(replay.repo,replay.queue,job,replay.snapshot)
        replay.assertNotIn(outcome, ('retry','dead','failed'), replay.queue.get(job['job_key'])['last_error'])
    else:
        replay.fail('Gazette handoff exceeded bounded turns')
    return entry['id']
