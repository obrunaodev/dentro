"""Collect official attachments for an approved opening without changing catalog identity."""

import time
from zoneinfo import ZoneInfo
from datetime import datetime

from psycopg.errors import LockNotAvailable
from psycopg.types.json import Jsonb

from rebuild.blind.handoff import discover
from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings import dossier_queue
from rebuild.listings.range_content import _pdf_text


def collect(notice, policy, first_day, storage, *, crawler=discover, extract=_pdf_text):
    """Acquire scoped attachment versions and prepare bounded native text with per-page gaps."""
    deadline = time.monotonic()+210
    report, receipts = crawler(notice,policy,(first_day.isoformat(),datetime.now(ZoneInfo('America/Sao_Paulo')).date().isoformat()))
    documents, origins = {}, set()
    for document in report['documents']:
        for item in document['attachments']:
            checksum, url = item['sha256'], item['url']
            if checksum not in documents:
                raw = receipts[url]['raw']
                if digest(raw) != checksum or storage.ensure(raw)['content_digest'] != checksum:
                    raise ValueError('Dossier attachment digest mismatch')
                try:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Dossier extraction budget exhausted')
                    pages = extract(raw,min(deadline,time.monotonic()+30))
                except (OSError,ValueError) as error:
                    report['gaps'].append({'url':url,'reason':str(error)[:240],'kind':'extraction'})
                    pages = []
                documents[checksum] = (len(raw),pages)
            origins.add((url,checksum))
    report.pop('notice',None)
    report['excerpts'] = excerpts(documents,origins)
    return report, documents, origins


def excerpts(documents, origins):
    """Index literal source excerpts for the dossier summary without inferring values."""
    topics = {'cargos':('cargo','especialidade'), 'vagas':('vagas','cadastro de reserva'),
              'lotação':('lotacao','local de exercicio'), 'remuneração':('remuneracao','vencimento'),
              'inscrições':('periodo de inscricoes','das inscricoes'), 'cronograma':('cronograma','data da prova')}
    result = {}
    for url, checksum in sorted(origins):
        for page, text in enumerate(documents[checksum][1],1):
            for line in text.splitlines():
                literal = line.strip()
                if not 12 <= len(literal) <= 420:
                    continue
                label = normalized(literal)
                for topic, terms in topics.items():
                    if any(label.startswith(term) for term in terms) and len(result.get(topic,())) < 4:
                        result.setdefault(topic,[]).append({'text':literal,'page':page,'source_url':url,
                                                           'content_digest':checksum})
    return result


class _LostLease(RuntimeError):
    """Roll back any work staged before the lease expired."""


def _store_inventory(connection, job, documents, origins):
    for checksum,(size,pages) in sorted(documents.items()):
        connection.execute('INSERT INTO public.dentro_iaia_dossier_body VALUES (%s,%s) ON CONFLICT DO NOTHING',
                           (checksum,size))
        for number, page in enumerate(pages,1):
            connection.execute('''INSERT INTO public.dentro_iaia_dossier_page VALUES (%s,%s,%s,%s)
                ON CONFLICT (content_digest,page) DO UPDATE SET text_content=excluded.text_content,issue=excluded.issue
                WHERE dentro_iaia_dossier_page.text_content IS NULL''',
                (checksum,number,page if page.strip() else None,None if page.strip() else 'native_text_missing'))
    for url,checksum in sorted(origins):
        connection.execute('''INSERT INTO public.dentro_iaia_dossier_inventory_origin VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT DO NOTHING''', (job.contest_id,job.generation,job.attempts,url,checksum))


def _current_edition(connection, job):
    if job.candidate_id is None:
        return None
    work = dossier_queue.active_edition(connection, job.candidate_id)
    if (work is None or dossier_queue.edition_digest(work) != job.edition_digest
            or not dossier_queue.edition_matches_act(connection, job, work)):
        return None
    if 'legacy_recovery' in work['approval']:
        from rebuild.catalog.legacy_edition_store import recovery_contest

        proof = work['manifest']
        if recovery_contest(connection,proof['reference_sequence'],work['candidate'],proof) != str(job.contest_id):
            return None
    return work


def finish(connection, job, report, documents, origins, *, issue=None):
    """Commit a bounded attempt on the current lease and keep any earlier successful inventory."""
    try:
        with connection.transaction():
            # Publishers acquire the source/checkpoint locks before touching the dossier queue.
            return _finish_locked(connection, job, report, documents, origins, issue)
    except (_LostLease, LockNotAvailable):
        return 'held'


def _finish_locked(connection, job, report, documents, origins, issue):
    work = _current_edition(connection, job)
    lease = (job.contest_id,job.generation,job.token)
    condition = 'contest_id=%s AND generation=%s AND lease=%s AND leased_until>clock_timestamp()'
    if connection.execute(f'SELECT 1 FROM public.dentro_iaia_dossier_queue WHERE {condition}',lease).fetchone() is None:
        return 'held'
    if work is None:
        report, documents, origins = None, {}, set()
        issue = 'verified_act_event_resolution_pending' if job.act_revision else 'edition_approval_inactive'
    missing = any(not pages or any(not page.strip() for page in pages) for _,pages in documents.values())
    complete = bool(report and report['status']=='complete_supported_graph' and documents and not missing)
    state = 'complete' if complete else 'pending' if work is not None and job.attempts<3 else 'partial'
    _store_inventory(connection,job,documents,origins)
    if work is not None and 'legacy_recovery' in work['approval']:
        from rebuild.catalog.official_publisher import _lane

        # Withdrawals serialize on the transfer lane. Acquire it only for the final receipt.
        _lane(connection)
        if _current_edition(connection,job) is None:
            raise _LostLease()
    stored = Jsonb(report) if report is not None else None
    result = connection.execute(f'''UPDATE public.dentro_iaia_dossier_queue SET state=%s,lease=NULL,leased_until=NULL,
        issue=%s,attempt_report=%s,next_attempt=clock_timestamp()+interval '30 minutes',
        successful_report=CASE WHEN %s THEN %s ELSE successful_report END,
        successful_generation=CASE WHEN %s THEN generation ELSE successful_generation END,
        successful_attempt=CASE WHEN %s THEN attempts ELSE successful_attempt END
        WHERE {condition}''', (state,issue,stored,complete,stored,complete,complete,*lease))
    if result.rowcount != 1:
        raise _LostLease()
    return state


def _article(work, artifacts, storage):
    from rebuild.listings import daily_edition, daily_dou_article, daily_dou_continuation, daily_local_openings

    manifest = work['manifest']
    raw = daily_edition._restore_artifacts(storage,artifacts,manifest)
    if 'evidence' in manifest:
        publication = work['candidate']['publication']
        receipt = manifest['evidence']['receipts'][0]
        return daily_dou_article.read_article_evidence(
            publication, work['day'], {**receipt,'raw':raw[receipt['sha256']]})['text']
    reader = daily_dou_continuation if work['source']=='dou' else daily_local_openings
    return reader.replay(manifest['capture'],raw)['article_text']


def run_one(connection, artifacts, storage, policy):
    """Process a verified full edition or record the act-only event-resolution boundary."""
    from pypdf.errors import PdfReadError
    from rebuild.evidence.storage import StorageError

    job = dossier_queue.claim(connection)
    if job is None:
        return {'state':'idle'}
    summary = {'contest_id':str(job.contest_id),'generation':job.generation}
    try:
        with connection.transaction():
            work = _current_edition(connection, job)
        if work is None:
            return {**summary,'state':finish(connection,job,None,{},set())}
        article = _article(work,artifacts,storage)
        notice = {'url':work['candidate']['source_url'],'sha256':digest(article.encode()),
                  'text':article[:100000],'locator':{'candidate_id':job.candidate_id}}
        report, documents, origins = collect(notice,policy,work['day'],storage)
        if len(article)>len(notice['text']):
            report['status'] = 'incomplete'
            report['gaps'].append({'url':notice['url'],'reason':'Opening link scan exceeded text budget'})
    except LockNotAvailable:
        return {**summary,'state':'held'}
    except (OSError,ValueError,StorageError,PdfReadError) as error:
        return {**summary,'state':finish(connection,job,None,{},set(),issue=str(error)[:240])}
    report['opening_text'] = article
    return {**summary,'state':finish(connection,job,report,documents,origins),'documents':len(documents)}


def main():
    """Run one dossier claim or poll the existing PostgreSQL queue."""
    import argparse
    import json
    from pathlib import Path
    from rebuild.blind.handoff_trust import validate_policy
    from rebuild.listings import runner

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts',type=Path)
    parser.add_argument('--policy',type=Path)
    parser.add_argument('--enroll-history',type=int,metavar='LIMIT')
    parser.add_argument('--interval',type=int)
    args = parser.parse_args()
    if args.enroll_history is not None:
        from rebuild.listings.dossier_replay import replay

        if not 1 <= args.enroll_history <= 100 or args.interval is not None:
            parser.error('Historical enrollment requires a limit of 1–100 and runs once')
        with runner.connect() as connection:
            print(json.dumps(replay(connection,limit=args.enroll_history)),flush=True)
        return
    if args.artifacts is None or args.policy is None:
        parser.error('Dossier collection requires artifacts and a policy')
    if not 0 < args.policy.stat().st_size <= 65536 or args.interval is not None and not 5 <= args.interval <= 300:
        parser.error('Bounded policy and polling interval required')
    policy = json.loads(args.policy.read_bytes())
    validate_policy(policy)
    storage = runner.configured_public_storage()
    while True:
        with runner.connect() as connection:
            print(json.dumps(run_one(connection,args.artifacts,storage,policy)),flush=True)
        if args.interval is None:
            break
        time.sleep(args.interval)


if __name__ == '__main__':
    main()
