"""Rehearse validation upgrades only on an explicitly marked, network-isolated PostgreSQL copy."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.postgres import PostgresRepository
from tools.validate_c12_production_copy import _baseline,_private_snapshot


def require_copy(marker_path):
    """Refuse unmarked or externally addressed databases before repository initialization."""
    marker=json.loads(Path(marker_path).read_text())
    if not isinstance(marker,dict):raise ValueError('Invalid clone marker')
    if (os.environ.get('DENTRO_V12_ISOLATED_COPY')!='1' or os.environ.get('PGHOST')!='dentro-v12-postgres'
            or marker.get('page_checksums_verified') is not True or marker.get('relation_integrity_verified') is not True
            or marker.get('disposable_clone') is not True):
        raise ValueError('A verified disposable V12 PostgreSQL clone is required')
    with psycopg.connect('') as db:
        actual=str(db.execute('SELECT system_identifier FROM pg_control_system()').fetchone()[0])
    if actual!=str(marker['system_identifier']):raise ValueError('Unexpected database identity')
    return marker


def save(path,value):
    """Atomically checkpoint sanitized verification results in the private output directory."""
    target=Path(path);pending=target.with_suffix('.pending')
    pending.write_text(json.dumps(value,indent=2,default=str)+'\n');pending.replace(target)


def legacy_child(limit,interrupt):
    from app.page_validation_migration import migrate_legacy_pages
    result=migrate_legacy_pages(PostgresRepository(''),limit=limit,apply=True)
    print(json.dumps(result),flush=True)
    if interrupt:os._exit(23)


def legacy_rehearsal(output):
    command=[sys.executable,__file__,'--marker',str(output/'verified-copy.json'),'--legacy-batch']
    interrupted=subprocess.run([*command,'1','--interrupt-after-batch'],capture_output=True,text=True,timeout=60)
    if interrupted.returncode!=23:raise RuntimeError(interrupted.stderr[-400:])
    resumed=subprocess.run([*command,'2'],capture_output=True,text=True,timeout=60,check=True)
    first,second=json.loads(interrupted.stdout),json.loads(resumed.stdout)
    before={page['id'] for page in first['pages']};after={page['id'] for page in second['pages']}
    if not before or not after or before & after:raise ValueError('Legacy cursor did not resume disjoint committed batches')
    return {'interrupted_exit':23,'first_batch':first,'resumed_batch':second}


def cache_fingerprint(db):
    digest=hashlib.sha256();count=0
    with db.cursor(name='v12_cache_fingerprint') as cursor:
        cursor.execute('SELECT digest,page,stage,policy_version,payload,validation,created_at FROM document_page_versions ORDER BY digest,page,stage,policy_version')
        while rows:=cursor.fetchmany(128):
            for row in rows:
                digest.update(json.dumps(row,default=str,separators=(',',':')).encode()+b'\n');count+=1
    return {'rows':count,'sha256':digest.hexdigest()}


def schema_rehearsal(output, expected_version):
    """Reject the wrong baseline before exercising both complete migration passes."""
    if type(expected_version) is not int or expected_version<1:
        raise ValueError('An explicit production baseline schema version is required')
    with psycopg.connect('') as db:
        old=db.execute('SELECT MAX(version) FROM ingestion_schema_versions').fetchone()[0]
        if old!=expected_version:
            raise ValueError(f'Expected baseline schema {expected_version}, found {old}')
        users,counts,private=_baseline(db)
        cache=cache_fingerprint(db)
    timings=[]
    for turn in range(2):
        start=time.monotonic()
        if turn==0:PostgresRepository('')
        else:
            from app.postgres import SCHEMA,PLATFORM_SCHEMA,POSTGRES_ENROLLMENT_SCHEMA
            with psycopg.connect('') as db:
                db.execute('SELECT pg_advisory_xact_lock(693582911)')
                db.execute(SCHEMA);db.execute(PLATFORM_SCHEMA)
                db.execute(POSTGRES_ENROLLMENT_SCHEMA)
        timings.append(time.monotonic()-start)
    with psycopg.connect('') as db:
        after_users,after_counts,_=_baseline(db)
        if users!=after_users or counts!=after_counts or private!=_private_snapshot(db,users,private):
            raise ValueError('Upgrade changed existing accounts or baseline rows')
        version=db.execute('SELECT MAX(version) FROM ingestion_schema_versions').fetchone()[0]
    save(output/'baseline.json',{'users':users,'counts':counts,'private':private,'cache':cache})
    return {'before_version':old,'after_version':version,'migration_seconds':timings,'original_accounts_preserved':True,'baseline_counts':counts}


def provision_runtime_logins():
    """Provision separate restricted producer and validator logins in the copied schema."""
    login='v12_validator_'+secrets.token_hex(6);app='v12_application_'+secrets.token_hex(6)
    passwords={role:secrets.token_urlsafe(24) for role in (login,app)}
    with psycopg.connect('') as db:
        schema=db.execute('SELECT current_schema()').fetchone()[0]
        for role in (login,app):
            db.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {}').format(sql.Identifier(role),sql.Literal(passwords[role])))
    subprocess.run([sys.executable,'deploy/maintenance/provision_page_validation.py','--application-login',app,'--validator-login',login,'--schema',schema],
        env={**os.environ,'DATABASE_URL':''},capture_output=True,text=True,timeout=30,check=True)
    return {'validator':make_conninfo('',user=login,password=passwords[login]),'application':make_conninfo('',user=app,password=passwords[app])}


def retained_document(repo,output):
    """Select public legacy evidence by retained provenance and exact archived bytes."""
    from collectors.archive import ArchiveEvidenceUnavailable
    from app.pdf_text import ExtractionError
    from app.ingestion_pdf import archived_pdf_path
    diagnostics={'candidates':0,'invalid_metadata':0,'bytes_unavailable':0,'invalid_pdf':0}
    seen=set()
    for document,page,cached in retained_pdf_candidates(repo):
        diagnostics['candidates']+=1
        if not valid_retained_pdf_metadata(document,page,cached):
            diagnostics['invalid_metadata']+=1;continue
        cached=json.loads(cached)
        identity=(document['archive_key'],page)
        if identity in seen:continue
        seen.add(identity)
        try:path=archived_pdf_path(document)
        except ArchiveEvidenceUnavailable:
            path=restore_public_bytes(document,output)
            if path is None:
                diagnostics['bytes_unavailable']+=1;continue
            path=archived_pdf_path(document)
        except ExtractionError:
            diagnostics['invalid_pdf']+=1;continue
        save(Path(output)/'pdf-selection.json',{**diagnostics,'selected':True,'document_sha256':document['sha256'],'page':page})
        return document,page,cached,str(path)
    save(Path(output)/'pdf-selection.json',{**diagnostics,'selected':False})
    raise ValueError('No retained legacy PDF selected: '+json.dumps(diagnostics,sort_keys=True))


def retained_pdf_candidates(repo):
    """Read at most sixteen public identities per registry without creating V2 rows."""
    with repo.connection() as db:
        db.execute('SET TRANSACTION READ ONLY')
        db.execute("SET LOCAL statement_timeout='5s'")
        modern=db.execute("""SELECT DISTINCT ON (v.digest) v.digest,v.payload,p.page,p.payload AS cached
            FROM resource_versions v JOIN LATERAL (SELECT page,payload FROM document_page_versions
                WHERE digest=v.digest AND stage='native' ORDER BY page,policy_version DESC LIMIT 1) p ON TRUE
            WHERE v.media_type='application/pdf' ORDER BY v.digest,v.resource_key,v.revision DESC LIMIT 16""").fetchall()
        # This registry is written only after register_documents authorizes a full public PDF.
        # It predates resource_versions and preserves both the file and publication URLs.
        legacy=db.execute("""SELECT DISTINCT ON (o.digest) o.digest,o.archive_key,o.url,o.publication_url,p.page,p.payload AS cached
            FROM document_origins o JOIN LATERAL (SELECT page,payload FROM document_page_versions
                WHERE digest=o.digest AND stage='native' ORDER BY page,policy_version DESC LIMIT 1) p ON TRUE
            ORDER BY o.digest,o.archive_key,o.url,o.publication_url LIMIT 16""").fetchall()
    for row in modern:
        try:document=json.loads(row['payload'])
        except (TypeError,json.JSONDecodeError):document=None
        if isinstance(document,dict) and document.get('sha256')!=row['digest']:document=None
        yield document,row['page'],row['cached']
    for row in legacy:
        yield {'sha256':row['digest'],'archive_key':row['archive_key'],'url':row['url'],
            'publication_url':row['publication_url'],'media_type':'application/pdf'},row['page'],row['cached']


def valid_retained_pdf_metadata(document,page,cached):
    """Reject malformed provenance and cache records without granting validation authority."""
    from urllib.parse import urlsplit
    from collectors.archive import validate_archive_key
    if (not isinstance(document,dict) or document.get('media_type')!='application/pdf'
            or not isinstance(document.get('url'),str) or type(page) is not int or page<1):return False
    try:
        validate_archive_key(document.get('archive_key'),document.get('sha256'))
        url=urlsplit(document.get('url',''))
        payload=json.loads(cached)
    except (TypeError,ValueError):return False
    return (url.scheme in ('http','https') and bool(url.hostname) and isinstance(payload,dict)
        and type(payload.get('page')) is int and payload['page']==page and isinstance(payload.get('text'),str))


def restore_public_bytes(document,output):
    from collectors.archive import validate_archive_key,read_public_archive
    validate_archive_key(document['archive_key'],document['sha256'])
    candidates=[Path(root)/document['archive_key'] for root in json.loads(os.environ['V12_ARCHIVE_ROOTS'])]
    for directory in json.loads(os.environ['V12_RETAINED_PDF_DIRS']):
        paths=sorted(Path(directory).glob('*.pdf'))
        if len(paths)>32:raise ValueError('Retained public PDF search exceeds 32 files')
        candidates.extend(paths)
    for path in candidates:
        if not path.is_file() or not 1<=path.stat().st_size<=25*1024*1024:continue
        body=path.read_bytes()
        if hashlib.sha256(body).hexdigest()!=document['sha256']:continue
        if not body.startswith(b'%PDF-') or b'%%EOF' not in body[-16384:]:continue
        target=Path(os.environ['DENTRO_SOURCE_ARCHIVE'])/document['archive_key']
        target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(body)
        return read_public_archive(document['archive_key'],document['sha256'],25*1024*1024)[0]
    return None


def validation_rehearsal(repo,validator_url,output):
    from app.page_validation_jobs import enqueue_validation
    from app.page_validation_store import retain_candidate,retain_policy
    from app.page_validation_policy import runtime_policy_fields
    from app.page_validation_worker import run_page_validation
    from app.ingestion_routes import set_route,capture_routes
    from app.job_queue import JobQueue
    from app.pdf_text import native_pdf_page
    from app.postgres import PostgresRepository
    document,page,legacy,path=retained_document(repo,output)
    source='v12-quality-'+secrets.token_hex(4)
    for route in ('shared-resources','source:'+source):
        with repo.connection() as db:current=db.execute('SELECT epoch FROM ingestion_routes WHERE id=?',(route,)).fetchone()
        set_route(repo,route,'v2',0 if current is None else current[0],{'reason':'isolated V12 quality canary'})
    native=native_pdf_page(path,page)
    fields=runtime_policy_fields()
    with repo.connection() as db:
        db.execute("INSERT INTO discovery_records VALUES (?,'retained',1,'publication','{}','pending','{}',NULL,0)",(source,))
        policy=retain_policy(db,*fields);fence=capture_routes(db,['shared-resources','source:'+source],'v2')
        original=retain_candidate(db,document['sha256'],page,'native',native,'v12-retained',hashlib.sha256(b'v12').hexdigest())
        old=retain_candidate(db,document['sha256'],page,'native',{k:v for k,v in legacy.items() if k not in ('validation','independent_verification')},'legacy-cache-import-v12',hashlib.sha256(b'legacy').hexdigest())
        changed=retain_candidate(db,document['sha256'],page,'native',{**native,'text':native['text']+'\nV12 controlled mismatch'},'v12-mismatch',hashlib.sha256(b'v12').hexdigest())
    worker=object.__new__(PostgresRepository);worker.database_url=validator_url
    outcomes=[]
    for candidate in (old,original,changed,original):
        with repo.connection() as db:
            selected=db.execute('SELECT generation FROM page_validation_selections WHERE document_sha256=? AND page=? AND policy_id=?',(document['sha256'],page,policy)).fetchone()
        snapshot={'selection_generation':0 if selected is None else selected[0],'native_candidate_id':original,'document':document,'record_key':'retained','record_revision':1}
        key=enqueue_validation(repo,candidate,policy,snapshot,fence,source)
        job=JobQueue(worker).claim(['ingestion_validation'],lease_seconds=180)
        if job is None or job['payload']['request_id']!=key:raise ValueError('Unexpected validation job selected')
        result=run_page_validation(worker,job)
        if result.outcome!='succeeded':raise ValueError('Validation did not finish: '+result.outcome)
        with repo.connection() as db:
            state=dict(db.execute('''SELECT s.generation,s.decision_id,d.outcome FROM page_validation_selections s
                JOIN page_validation_decisions d ON d.id=s.decision_id WHERE s.document_sha256=? AND s.page=? AND s.policy_id=?''',(document['sha256'],page,policy)).fetchone())
            state['publication_revision']=db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
        outcomes.append(state)
    if outcomes[1]['outcome']!='accepted' or outcomes[2]['outcome']=='accepted' or outcomes[3]['outcome']!='accepted':raise ValueError('Expected accepted, mismatch and restored outcomes')
    if outcomes[3]['generation']<=outcomes[2]['generation'] or outcomes[3]['publication_revision']<=outcomes[2]['publication_revision']:raise ValueError('Rollback rewound a revision')
    return {'document_sha256':document['sha256'],'page':page,'policy_id':policy,'worker_outcomes':outcomes,'immutable_history_preserved':True}


def catalog_rehearsal(repo,output):
    from app.ingestion_routes import set_route,capture_routes
    from app.ingestion_cutover import checkpoint_catalog,restore_catalog
    from app.catalog_projection import publish_catalog
    from app.job_queue import JobQueue
    # This controlled publication fixture is explicit; the copied production rows are never replaced.
    tag='v12-publication-'+secrets.token_hex(4);source=tag+'-source'
    payload={'id':tag,'identity_evidence':{'source_id':source}}
    from app.domain import Opportunity
    repo.put_reviewed_opportunity(Opportunity(tag,'V12 isolated publication canary','Verification fixture','federal','authorized','unconfirmed','DF','statutory','concurso','https://example.org/v12',details={'notice_id':'1/2026'}))
    record=repo.public_records(tag)[0]
    with repo.connection() as db:
        db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,0)',(tag,tag,json.dumps(payload)))
        db.execute('INSERT INTO catalog_records VALUES (?,1,?,0)',(tag,json.dumps(record)))
    for route in ('shared-resources','catalog-publication','source:'+source):
        with repo.connection() as db:row=db.execute('SELECT epoch FROM ingestion_routes WHERE id=?',(route,)).fetchone()
        set_route(repo,route,'paused',0 if row is None else row[0],{'reason':'isolated V12 checkpoint'})
    checkpoint_catalog(repo,tag,[tag])
    owner=repo.create_user(tag,'v12-private-fixture');repo.set_profile(owner,'Written after the rollback checkpoint')
    with repo.connection() as db:
        changed={**record,'title':'V12 controlled changed publication'}
        db.execute('UPDATE opportunities SET payload=? WHERE id=?',(json.dumps(changed),tag))
        db.execute('UPDATE catalog_records SET payload=? WHERE opportunity_id=?',(json.dumps(changed),tag))
        changed_revision=db.execute('UPDATE catalog_state SET revision=revision+1 WHERE id=1 RETURNING revision').fetchone()[0]
    restored=restore_catalog(repo,tag)
    if restored['revision']<=changed_revision or repo.get_profile(owner)!='Written after the rollback checkpoint':raise ValueError('Catalog rollback lost a later write or rewound revision')
    with repo.connection() as db:
        actual=json.loads(db.execute('SELECT payload FROM catalog_records WHERE opportunity_id=?',(tag,)).fetchone()[0])
    if actual!=record:raise ValueError('Checkpoint content was not restored')
    with repo.connection() as db:epoch=db.execute("SELECT epoch FROM ingestion_routes WHERE id='catalog-publication'").fetchone()[0]
    set_route(repo,'catalog-publication','v2',epoch,{'reason':'isolated V12 new publication'})
    with repo.connection() as db:fence=capture_routes(db,['catalog-publication'],'v2')
    queue=JobQueue(repo);queue.enqueue('catalog_publish',tag,{'_ingestion_fence':fence},priority=100)
    job=queue.claim(['catalog_publish'])
    if job is None or job['job_key']!=tag:raise ValueError('Unexpected publisher job')
    publication=publish_catalog(repo,job,str(output/'catalog.json'));queue.finish(job)
    if 'snapshot_id' not in publication:raise ValueError('Restored publication remains blocked: '+str(publication))
    published=json.loads((output/'catalog.json').read_text())
    if not any(item['id']==tag and item['title']==record['title'] for item in published['items']):raise ValueError('Restored canary missing from snapshot')
    return {'restored_revision':restored['revision'],'publication':publication,'later_write_preserved':True,'controlled_fixture':True}


def recover_publisher(repo,output):
    from app.catalog_projection import publish_catalog
    from app.job_queue import JobQueue
    key=(output/'recovery-publisher-key').read_text().strip()
    if not key.startswith('v12-publication-'):raise ValueError('Unexpected recovery publisher')
    queue=JobQueue(repo);previous=queue.get(key)
    if previous is None:raise ValueError('Missing copy-only publisher')
    if previous['state']=='succeeded':return {'already_acknowledged':True}
    if previous['state']=='running' and previous['lease_until']>time.time():raise ValueError('Wait for the crashed publisher lease to expire')
    job=queue.claim(['catalog_publish'])
    if job is None or job['job_key']!=key:raise ValueError('Unexpected recovery publisher claim')
    before=json.loads((output/'catalog.json').read_text())
    after=publish_catalog(repo,job,str(output/'catalog.json'))
    if after.get('snapshot_id')!=before['snapshot_id']:raise ValueError('Unchanged publication was duplicated')
    queue.finish(job)
    return {'same_snapshot_id':True,'acknowledged':True}


def query_plans(repo,output):
    queries={'cache_cursor':("SELECT * FROM document_page_versions WHERE (digest,page,stage,policy_version)>(?,?,?,?) ORDER BY digest,page,stage,policy_version LIMIT 32",('',0,'',0)),
        'queue_cursor':("SELECT id,state FROM worker_jobs WHERE id>? ORDER BY id LIMIT 32",('',))}
    plans={}
    with repo.connection() as db:
        for label,(statement,args) in queries.items():
            plans[label]=db.execute('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+statement,args).fetchone()[0]
    save(output/'query-plans.json',plans)
    return plans


def transaction_metrics(repo,output):
    from app.page_validation_migration import migrate_legacy_pages
    baseline=json.loads((output/'baseline.json').read_text())
    receipt=json.loads((output/'receipt.json').read_text())
    if receipt.get('complete') is not True:raise ValueError('Complete the primary rehearsal before collecting timings')
    validation=receipt['stages']['validation']['result'];policy=validation['policy_id']
    started=time.monotonic();batch=migrate_legacy_pages(repo,limit=1,apply=True)
    result={'legacy_batch_transaction_seconds':time.monotonic()-started,'archived_rows':len(batch['pages'])}
    save(output/'transaction-metrics.json',result)
    with repo.connection() as db:
        result['validation_jobs']=db.execute("""SELECT COUNT(*) FROM page_validation_requests request JOIN worker_jobs job
            ON job.job_key='page-validation:' || request.id WHERE job.payload::jsonb->>'source_id' LIKE ?""",('v12-quality-%',)).fetchone()[0]
        slot=db.execute('SELECT slot FROM page_validation_targets LIMIT 1').fetchone()[0]
        statements={'current_validation_job':("""SELECT job.id,job.state FROM page_validation_targets target
            JOIN page_validation_requests request ON request.id=target.request_id
            JOIN worker_jobs job ON job.job_key='page-validation:' || request.id WHERE target.slot=? AND request.policy_id=?""",(slot,policy)),
            'obsolete_validation_jobs':("""SELECT j.id,j.state FROM worker_jobs j LEFT JOIN page_validation_requests request
            ON j.job_key='page-validation:' || request.id WHERE j.state IN ('queued','dead') AND
            ((j.kind='ingestion_validation' AND request.policy_id<>?) OR (j.kind='ingestion_gazette_vision'
            AND (j.payload::jsonb->>'cached_reverify' IS NOT NULL OR j.payload::jsonb->>'cached_url_reverify' IS NOT NULL)
            AND j.payload::jsonb->>'explicit_vision_retry' IS NULL))
            AND NOT EXISTS (SELECT 1 FROM page_validation_job_migrations migrated WHERE migrated.old_job_id=j.id)
            AND j.id>? ORDER BY j.id LIMIT 32""",(policy,''))}
        for label,(statement,args) in statements.items():
            result[label]=db.execute('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+statement,args).fetchone()[0]
    with psycopg.connect('') as db:
        if _private_snapshot(db,baseline['users'],baseline['private'])!=baseline['private'] or cache_fingerprint(db)!=baseline['cache']:
            raise ValueError('Timing probe changed original account references or extraction cache')
    result['original_references_and_cache_unchanged']=True
    save(output/'transaction-metrics.json',result)
    print('V12 transaction metrics captured')


def audit_decision_history(repo,output):
    """Verify restored pointers and every retained decision/event from the recorded worker cohort."""
    validation=json.loads((output/'receipt.json').read_text())['stages']['validation']['result']
    outcomes=validation['worker_outcomes'];expected={item['decision_id'] for item in outcomes}
    with repo.connection() as db:
        rows=db.execute('SELECT id FROM page_validation_decisions WHERE id IN ('+','.join('?' for _ in expected)+')',tuple(sorted(expected))).fetchall()
        if {row['id'] for row in rows}!=expected:raise ValueError('Rollback lost immutable decision history')
        events=db.execute('''SELECT COUNT(*) FROM page_validation_outbox event JOIN page_validation_requests request ON request.id=event.request_id
            JOIN page_validation_candidates candidate ON candidate.id=request.candidate_id
            WHERE candidate.document_sha256=? AND candidate.page=? AND request.policy_id=?''',
            (validation['document_sha256'],validation['page'],validation['policy_id'])).fetchone()[0]
        selected=db.execute('SELECT generation,decision_id FROM page_validation_selections WHERE document_sha256=? AND page=? AND policy_id=?',
            (validation['document_sha256'],validation['page'],validation['policy_id'])).fetchone()
    if events<len(outcomes) or selected['generation']!=outcomes[-1]['generation'] or selected['decision_id']!=outcomes[-1]['decision_id']:
        raise ValueError('Rollback lost an event or its current selection advanced unexpectedly')
    result={'retained_decisions':len(rows),'retained_events':events,'selected_generation':selected['generation'],
        'selected_decision_id':selected['decision_id'],'immutable_history_preserved':True}
    save(output/'decision-history-audit.json',result)
    print('V12 immutable decision history verified')
    return result



def main():
    """Run bounded gates and preserve completed stages across explicit resumes."""
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--marker',required=True)
    parser.add_argument('--output',default='/proof');parser.add_argument('--legacy-batch',type=int)
    parser.add_argument('--expected-schema',type=int)
    parser.add_argument('--audit-only',action='store_true');parser.add_argument('--metrics-only',action='store_true');parser.add_argument('--resume',action='store_true');parser.add_argument('--archive-root',action='append',default=[])
    parser.add_argument('--retained-pdf-dir',action='append',default=[])
    parser.add_argument('--interrupt-after-batch',action='store_true');args=parser.parse_args()
    require_copy(args.marker)
    if args.legacy_batch is not None:return legacy_child(args.legacy_batch,args.interrupt_after_batch)
    if args.expected_schema is None or args.expected_schema<1:
        parser.error('--expected-schema must identify the verified production baseline')
    output=Path(args.output)
    os.environ['V12_ARCHIVE_ROOTS']=json.dumps(args.archive_root)
    os.environ['V12_RETAINED_PDF_DIRS']=json.dumps(args.retained_pdf_dir)
    if args.audit_only:return audit_decision_history(PostgresRepository(''),output)
    if args.metrics_only:return transaction_metrics(PostgresRepository(''),output)
    path=output/'receipt.json'
    if path.exists() and not args.resume:raise ValueError('Existing receipt requires explicit --resume')
    receipt=json.loads(path.read_text()) if args.resume else {'started_at':time.time(),'stages':{},'complete':False}
    if receipt.get('complete'):raise ValueError('Rehearsal already complete')
    if 'failure' in receipt:receipt.setdefault('prior_failures',[]).append(receipt.pop('failure'))
    try:
        for label,action in (('schema',lambda:schema_rehearsal(output,args.expected_schema)),('legacy',lambda:legacy_rehearsal(output))):
            if label in receipt['stages']:continue
            started=time.monotonic();receipt['stages'][label]=action();receipt['stages'][label]['seconds']=time.monotonic()-started;save(output/'receipt.json',receipt)
        repo=PostgresRepository('');logins=provision_runtime_logins()
        application=object.__new__(PostgresRepository);application.database_url=logins['application']
        for label,action in (('validation',lambda:validation_rehearsal(application,logins['validator'],output)),('publisher_recovery',lambda:recover_publisher(application,output) if (output/'recovery-publisher-key').exists() else {'not_required':True}),('catalog',lambda:catalog_rehearsal(application,output)),('plans',lambda:query_plans(repo,output))):
            if label in receipt['stages']:continue
            started=time.monotonic();value=action();receipt['stages'][label]={'result':value,'seconds':time.monotonic()-started};save(output/'receipt.json',receipt)
        baseline=json.loads((output/'baseline.json').read_text())
        with psycopg.connect('') as db:
            if _private_snapshot(db,baseline['users'],baseline['private'])!=baseline['private'] or cache_fingerprint(db)!=baseline['cache']:raise ValueError('Original references or cached extraction changed')
        audit_decision_history(repo,output)
        receipt.update(complete=True,finished_at=time.time(),original_references_preserved=True,unchanged_extraction_cache=True)
    except Exception as error:
        receipt['failure']={'type':type(error).__name__,'message':str(error)[:600]};raise
    finally:save(output/'receipt.json',receipt)
    print('V12 isolated production-copy gates passed')


if __name__=='__main__':main()
