"""Progress settled official daily discoveries into exact full-edital historical references."""

import argparse
from datetime import date, datetime, timezone
from functools import partial
import json
from pathlib import Path
import re
import sys
import time
from zoneinfo import ZoneInfo

from psycopg import OperationalError
from pypdf.errors import PdfReadError

from rebuild.core.text import normalized
from rebuild.catalog import edition_authorization_link, edition_catalog, edition_opening_policy
from rebuild.catalog.legacy_edition_evidence import capture_legacy_evidence
from rebuild.catalog.legacy_edition_store import (_reference, known_reference, recovery_targets,
                                                retain_recovery, seed_recovery_candidate)
from rebuild.evidence.storage import StorageError
from rebuild.events.transport import EventUnavailable, fetch
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest
from rebuild.listings import daily_edition_store as store, runner
from rebuild.listings import date_range, edition_role_lines, inlabs_listing
from rebuild.listings.daily_dou_store import selected_checkpoint
from rebuild.listings.inlabs_link import lookup
from rebuild.listings.pilot_schedule import PROFILES, ROOTS
from rebuild.listings.range_store import previous
from rebuild.listings.range_dou_pages import PUBLICATION_ID, _locator, _plan, capture_page
from rebuild.transport.bodies import retain


_MAX_ARTIFACT = 25 * 1024 * 1024
_ACQUISITION_TIME = 190
_BRASILIA = ZoneInfo('America/Sao_Paulo')
# A portal publication ID, or an INLABS act listed by inlabs_listing (the portal ID is not published there).
_IDENTITY = re.compile(PUBLICATION_ID.pattern+'|'+re.escape(inlabs_listing.PREFIX)+PUBLICATION_ID.pattern)


def _dou_candidates(payload):
    for row in payload['publications']:
        identity, kind = row['publication_id'], normalized(row.get('publication_type',''))
        excerpt = normalized(row.get('excerpt',''))
        if (not _IDENTITY.fullmatch(identity) or row['date']!=payload['day']
                or not normalized(row['title']).startswith('edital ')
                or (kind!='edital de concurso publico' and (kind!='edital' or 'concurso publico' not in excerpt))):
            continue
        try:
            _locator(row)
        except (KeyError,TypeError,ValueError):
            continue
        yield {'source':'dou','publisher_kind':'diario_oficial_da_uniao','publication_id':identity,
               'date':row['date'],'title':row['title'],'agency':row['issuer'],'listing_url':row['listing_url'],
               'source_url':row['url'],'gazette_url':row['url'],'publication':row}


def _discovery(connection, bodies):
    work = store.unread(connection)
    if work is None:
        return None
    payload = work['payload']
    try:
        if payload['adapter']=='dou':
            candidates = list(_dou_candidates(payload))
        else:
            from rebuild.listings import daily_local_openings
            candidates = daily_local_openings.discover(payload,bodies)
    except (FileNotFoundError,TimeoutError) as error:
        store.defer(connection,work,type(error).__name__)
        return {'source':work['root'],'day':str(work['day']),'state':'evidence_pending',
                'issue':type(error).__name__}
    except (OSError,ValueError,PdfReadError) as error:
        return {'read':store.retain(connection,work,[],str(error)[:500]),
                'source':work['root'],'day':str(work['day']),'state':'unresolved','issue':str(error)[:500]}
    withheld = {('dou',gap['publication_id']) for gap in payload['gaps']
                if payload['adapter']=='dou' and isinstance(gap.get('publication_id'),str)}
    return {'read':store.retain(connection,work,candidates,withheld=withheld),
            'source':work['root'],'day':str(work['day'])}


def _inlabs_discovery(connection, inlabs):
    """Read one INLABS listing day the portal listing did not cover (the DOU site refuses Dentro since 2026-11-26)."""
    work = store.unread_inlabs(connection)
    if work is None:
        return None
    try:
        inlabs_listing.replay(work['payload'],inlabs)
    except (OSError,ValueError) as error:
        reason = f'{type(error).__name__}: {error}'[:500]
        return {'read':store.retain_inlabs(connection,work,[],reason),'source':work['root'],
                'day':str(work['day']),'state':'unresolved','issue':reason}
    if store.portal_listed(connection,work['day']):
        # Rows cannot be matched one to one (two editais can share a title), so a covered day is not read again.
        return {'read':store.retain_inlabs(connection,work,[]),'source':work['root'],'day':str(work['day']),
                'state':'portal_listed'}
    return {'read':store.retain_inlabs(connection,work,list(_dou_candidates(work['payload']))),
            'source':work['root'],'day':str(work['day'])}


def _artifact_kind(raw):
    return 'pdf' if raw.startswith(b'%PDF-') else 'retained'


def _persist_artifacts(storage, directory, bodies):
    if (type(bodies) is not dict or not 1<=len(bodies)<=100
            or any(not isinstance(raw,bytes) or not 0<len(raw)<=_MAX_ARTIFACT or digest(raw)!=key
                   for key,raw in bodies.items())):
        raise ValueError('Bounded authentic official artifacts are required')
    if sum(map(len,bodies.values()))>80*1024*1024:
        raise ValueError('Combined complete-edital bytes exceed their load budget')
    result = {}
    for key,raw in bodies.items():
        kind = _artifact_kind(raw)
        written = storage.ensure(raw)['content_digest'] if kind=='pdf' else retain(directory,raw)
        if written!=key:
            raise StorageError('Stored official artifact differs from its original digest')
        result[key] = [kind,len(raw)]
    return result


def _restore_artifacts(storage,directory,manifest):
    result = {}
    for key,(kind,size) in manifest['artifacts'].items():
        if (not re.fullmatch(r'[a-f0-9]{64}',key) or type(size) is not int or not 0<size<=_MAX_ARTIFACT
                or kind not in ('pdf','retained')):
            raise ValueError('Stored official artifact reference is invalid')
        if kind=='pdf':
            raw = storage.read(key)
        else:
            with (directory/key).open('rb') as record:
                raw = record.read(size+1)
        if not isinstance(raw,bytes) or len(raw)!=size or digest(raw)!=key or _artifact_kind(raw)!=kind:
            raise ValueError('Stored official artifact is missing or differs from its captured bytes')
        result[key] = raw
    return result


def _verified_dou_listing(work, payload, directories):
    candidate = work['candidate']
    identity = candidate['publication_id']
    if (candidate not in _dou_candidates(payload)
            or any(gap.get('publication_id') == identity for gap in payload['gaps'])):
        raise ValueError('Retained DOU listing differs from the candidate')
    for directory in directories:
        # Either spool must independently replay the checkpoint's exact content-addressed listing.
        groups, gaps = _plan(payload, work['day'], [identity], directory.resolve())
        if not gaps and len(groups) == 1:
            return directory
    raise ValueError('Retained DOU listing could not be verified in either evidence directory')


def _verified_inlabs_listing(work, payload, inlabs):
    if inlabs is None:
        raise ValueError('An INLABS-listed edital needs the INLABS bodies folder')
    candidate = work['candidate']
    if inlabs_listing.replay(payload,inlabs).get(candidate['publication_id'])!=candidate['publication']:
        raise ValueError('Retained INLABS listing differs from the candidate')


class InlabsPending(Exception):
    """The DOU act's INLABS text may still arrive; the candidate waits without spending an attempt."""


def _listed_source(payload, row, inlabs):
    section, = payload['sections']
    raw = (inlabs/section['sha256']).read_bytes()
    return {'raw':raw,'sha256':digest(raw),'section':section['section'],'id_materia':row['id_materia'],
            'url':section['url'],'retrieved_at':section['retrieved_at']}


def _adapter_capture(connection,work,payload,directory,fetcher,inlabs=None):
    candidate = work['candidate']
    if work['source']=='dou':
        from rebuild.listings import daily_dou_continuation as reader
        if fetcher is fetch:
            # The public DOU HTML requires explicit content negotiation while its print endpoint serves PDF.
            fetcher = partial(fetch,accept='*/*')
        deadline = time.monotonic()+_ACQUISITION_TIME
        if payload['adapter']==inlabs_listing.ADAPTER:
            result,raw = reader.capture_inlabs(candidate['publication'],work['day'],deadline,fetcher,
                                               _listed_source(payload,candidate['publication'],inlabs))
            return result['manifest'],raw
        state,found = ('unlinked',None) if inlabs is None else lookup(
            connection,inlabs,work['day'],candidate['publication_id'],today=datetime.now(_BRASILIA).date())
        if state=='pending':
            raise InlabsPending(found)
        if state=='linked':
            result,raw = reader.capture_inlabs(candidate['publication'],work['day'],deadline,fetcher,found)
        elif inlabs is not None:
            # The DOU site refuses Dentro's article-page requests since 2026-11-25, so an act INLABS cannot
            # supply (an ambiguous link, or a day outside its window) is held rather than sent there.
            raise ValueError(f'DOU text unavailable: {found}')
        else:
            result,raw = reader.capture(candidate['publication'],work['day'],deadline,fetcher)
    else:
        from rebuild.listings import daily_local_openings as reader
        result,raw = reader.capture(payload,directory,candidate,fetcher=fetcher)
    return result['manifest'],raw


def _capture(connection,work,bodies,directory,storage,fetcher,inlabs=None):
    payload = store.checkpoint(connection,work)
    if work['source']=='dou':
        if payload['adapter']==inlabs_listing.ADAPTER:
            _verified_inlabs_listing(work,payload,inlabs)
        else:
            bodies = _verified_dou_listing(work,payload,(bodies,directory/'legacy-editions'/'bodies'))
        reference = known_reference(connection,work['candidate'])
        if reference is not None:
            recovered = _recover_existing(connection,work,directory,storage,fetcher,reference)
            if recovered is not None:
                return recovered
    capture,raw = _adapter_capture(connection,work,payload,bodies,fetcher,inlabs)
    # A DOU capture holds only the act's own printed pages, and a short edital fits on one of them.
    least = 1 if work['source']=='dou' else 2
    if not least<=capture['page_count']<=2000:
        raise ValueError(f'At least {least} authentic physical pages are required')
    artifacts = _persist_artifacts(storage,directory,raw)
    content_digest = capture.get('pdf_sha256') or digest(canonical(sorted(artifacts)))
    manifest = {'capture':capture,'artifacts':artifacts,'opening_page':capture.get('page_start',1),
                'document_digest':content_digest,
                'retrieved_at':datetime.now(timezone.utc).isoformat()}
    return store.capture(connection,work,manifest)


def _recover_existing(connection,work,directory,storage,fetcher,reference):
    sequence,opening,_,_,_ = reference
    candidate = work['candidate']
    deadline = time.monotonic()+_ACQUISITION_TIME
    edition,page = _locator(candidate['publication'])
    first,_ = capture_page(work['day'],edition,page,deadline,fetcher)
    try:
        evidence,raw = capture_legacy_evidence(candidate['publication'],opening,first['raw'],fetcher,deadline)
    except EventUnavailable:
        raise
    except ValueError:
        # A legacy reference does not qualify any uncorroborated part of a new source.
        return None
    artifacts = _persist_artifacts(storage,directory,raw)
    proof = {'evidence':evidence,'artifacts':artifacts,
             'reference_sequence':sequence,'first_page_digest':first['sha256']}
    return retain_recovery(connection,work,sequence,proof)


def _literal_locator(work,storage,directory):
    manifest = work['manifest']
    raw = _restore_artifacts(storage,directory,manifest)
    if work['source']=='dou':
        from rebuild.listings import daily_dou_continuation as reader
    else:
        from rebuild.listings import daily_local_openings as reader
    captured = reader.replay(manifest['capture'],raw)

    def locate(literal,page,*,role,authorization=False):
        find = reader.authorization_proof if authorization and work['source'] != 'dou' else reader.literal_proof
        proof = find(captured,literal,page=page)
        if work['source']=='dou':
            if role:
                edition_role_lines.geometric(captured,proof)
            return {'page':proof['page'],'start':proof['start'],'stop':proof['stop'],'page_digest':proof['sha256']}
        if role:
            edition_role_lines.textual(captured,proof)
        return {'page':proof['page'],'start':proof['word_start'],'stop':proof['word_end'],
                'page_digest':digest(canonical([manifest['document_digest'],page]))}

    return locate, captured.get('article_text')


def _assess(connection,work,review,storage,directory):
    if type(review) is not dict or not {'issuer_id','issuer_scope'}<=set(review):
        raise ValueError('Exact registered issuer and review required')
    with connection.transaction():
        authority = edition_catalog.issuer(connection,review['issuer_id'],review['issuer_scope'],work['source'])
    prove, article = _literal_locator(work,storage,directory)
    decision = edition_opening_policy.validate(review,work['candidate'],work['manifest'],authority[0],prove)
    if article:
        page = decision['proofs']['opening']['page']
        link = edition_authorization_link.derive(
            article,lambda literal, page, role: prove(literal,page,role=role,authorization=True),
            reviewed_role=decision['role'],citation_page=page)
        if link is not None:
            decision['authorization_link'] = link
    return {'review':review,'authority':list(authority),'decision':decision}


def approve(connection,identity,review,storage,directory):
    """Approve the source and printed role without directly publishing any catalog row."""
    if not re.fullmatch(r'[a-f0-9]{64}',identity):
        raise ValueError('Exact daily candidate digest required')
    work = store.read(connection,identity)
    if work is None or work['state'] not in ('captured','approved','queued','existing'):
        raise ValueError('Exact complete captured edital is required')
    return store.approve(connection,work,_assess(connection,work,review,storage,directory))


def seed_legacy_opening(connection, work):
    """Read at most one missing archive day before enqueuing its exact signed opening."""
    targets = recovery_targets(connection)
    if not targets:
        return None
    sources = [source for source in date_range.roots_and_profiles(ROOTS,PROFILES,[])
               if source[2]['adapter']=='dou']
    if len(sources) != 1:
        raise ValueError('One enrolled DOU archive root required for legacy recovery')
    root_id = sources[0][0]['id']
    observation_day = datetime.now(ZoneInfo('America/Sao_Paulo')).date().isoformat()
    for target in targets:
        sequence, envelope, *_ = target
        day = date.fromisoformat(envelope['payload']['source']['published_on'])
        window = day,day
        base = f'legacy-reference-{sequence}'
        for observation in (base, f'{base}-{observation_day}'):
            run = date_range.run_identity(sources,window,observation)
            row = previous(connection,run,root_id,day)
            selected = selected_checkpoint(connection,run,root_id,day) if row else None
            matched, seeded = _seed_retained_legacy(connection,target,run,root_id,day,selected)
            if seeded is not None:
                return seeded
            if matched:
                break
            if row is None or row[0]==1 and row[3]['state'] in ('blocked','partial'):
                date_range.run(connection,sources,window,observation,work,max_tasks=1,seconds=100,
                               retry_gaps=True,export_name=f'checkpoints-{run[:32]}.jsonl')
                selected = selected_checkpoint(connection,run,root_id,day)
                return _seed_retained_legacy(connection,target,run,root_id,day,selected)[1]
    return None


def _seed_retained_legacy(connection,target,run,root,day,row):
    if row is None or row[3]['state']=='blocked':
        return False, None
    attempt,_,receipt,payload = row
    candidates = [candidate for candidate in _dou_candidates(payload) if _reference(target,candidate) is not None]
    if len(candidates) != 1 or any(gap.get('publication_id')==candidates[0]['publication_id'] for gap in payload['gaps']):
        return False, None
    candidate, = candidates
    observed = {'run':run,'root':root,'day':day,'attempt':attempt,'receipt':receipt}
    if seed_recovery_candidate(connection,observed,candidate):
        return True, {'state':'legacy_discovered','candidate_id':store.key(candidate)}
    return True, None


def run_one(connection,work,directory,storage,*,fetcher=fetch,inlabs=None):
    """Read one settled source-day and process one independently leased full edital."""
    found = _discovery(connection,work/'bodies')
    if found is None and inlabs is not None:
        found = _inlabs_discovery(connection,inlabs)
    job = store.claim(connection)
    if not job:
        recovered = seed_legacy_opening(connection,directory/'legacy-editions')
        return {**(recovered or {'state':'idle'}),'discovery':found}
    try:
        if job['state']=='discovered':
            result = {'state':_capture(connection,job,work/'bodies',directory,storage,fetcher,inlabs)}
        else:
            approved = _assess(connection,job,job['approval']['review'],storage,directory)
            result = edition_catalog.enqueue(connection,job,approved['decision'])
    except InlabsPending as pending:
        result = {'state':store.wait(connection,job,f'Awaiting INLABS: {pending}'),'issue':str(pending)}
    except (OSError,ValueError,PdfReadError,StorageError) as error:
        reason = str(error)[:500]
        transient = isinstance(error,(OSError,StorageError,EventUnavailable))
        result = {'state':store.failed(connection,job,reason,retry=transient),'issue':reason}
    return {**result,'candidate_id':job['id'],'publication_id':job['candidate']['publication_id'],'discovery':found}


def _loop(args,storage):
    while True:
        try:
            with runner.connect() as connection:
                result = run_one(connection,args.work,args.artifacts,storage,inlabs=args.inlabs_bodies)
        except (OperationalError,OSError) as error:
            if args.interval is None:
                raise
            print(json.dumps({'state':'worker_error','error':type(error).__name__}),file=sys.stderr,flush=True)
        else:
            print(json.dumps(result,default=str,sort_keys=True),flush=True)
        if args.interval is None:
            return
        time.sleep(args.interval)


def main():
    """Run the full-edital worker or submit one exact source approval."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command',required=True)
    run = commands.add_parser('run')
    run.add_argument('--work',required=True,type=Path)
    run.add_argument('--interval',type=int)
    run.add_argument('--inlabs-bodies',type=Path,
                     help='the INLABS reader\'s bodies folder; DOU editais then take their text from INLABS')
    review = commands.add_parser('approve')
    review.add_argument('--candidate',required=True)
    review.add_argument('--review',required=True,type=Path)
    for command in (run,review):
        command.add_argument('--artifacts',required=True,type=Path)
    args = parser.parse_args()
    storage = runner.configured_public_storage()
    if args.command=='run':
        if args.interval is not None and not 5<=args.interval<=300:
            parser.error('Polling interval must be between 5 and 300 seconds')
        return _loop(args,storage)
    if not 0<args.review.stat().st_size<=16_000:
        parser.error('Bounded exact review input required')
    with runner.connect() as connection:
        state = approve(connection,args.candidate,decode(args.review.read_bytes()),storage,args.artifacts)
    print(json.dumps({'state':state,'candidate_id':args.candidate}))


if __name__=='__main__':
    main()
