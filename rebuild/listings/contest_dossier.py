"""Collect official attachments for an approved opening without changing catalog identity."""

import time
from uuid import uuid4
from zoneinfo import ZoneInfo
from datetime import datetime

from psycopg.types.json import Jsonb

from rebuild.blind.handoff import discover
from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_content import _pdf_text


def enqueue(connection, candidate, contest, manifest):
    """Record an approved opening's evidence identity in its publication transaction."""
    connection.execute('''INSERT INTO public.dentro_iaia_contest_dossier(candidate_id,contest_id,expected_digest)
        VALUES (%s,%s,%s) ON CONFLICT DO NOTHING''', (candidate,contest,digest(canonical(manifest))))


def claim(connection):
    """Lease one ready dossier and release the database lock before HTTP and extraction."""
    token = uuid4()
    with connection.transaction():
        row = connection.execute('''UPDATE public.dentro_iaia_contest_dossier d
            SET lease=%s,next_attempt=clock_timestamp()+interval '5 minutes'
            WHERE candidate_id=(SELECT candidate_id FROM public.dentro_iaia_contest_dossier
              WHERE state='pending' AND next_attempt<=clock_timestamp()
              ORDER BY next_attempt,candidate_id LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING candidate_id,expected_digest,attempts''',(token,)).fetchone()
    return (*row,token) if row else None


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


def finish(connection, claim_row, report, documents, origins, *, issue=None):
    """Commit text and provenance only on the current lease and approved original."""
    candidate, expected, attempts, token = claim_row
    with connection.transaction():
        row = connection.execute('''SELECT i.manifest FROM public.dentro_iaia_contest_dossier d
            JOIN public.dentro_iaia_daily_edition_intake i USING(candidate_id)
            WHERE candidate_id=%s AND d.lease=%s AND d.next_attempt>clock_timestamp()
              AND i.state IN ('queued','existing') AND i.conflict_at IS NULL FOR UPDATE OF d,i''',
            (candidate,token)).fetchone()
        if row is None or digest(canonical(row[0])) != expected:
            return 'held'
        missing = any(not pages or any(not page.strip() for page in pages) for _,pages in documents.values())
        state = 'complete' if report and report['status']=='complete_supported_graph' and documents and not missing else 'partial'
        if state=='partial' and attempts<2:
            state='pending'
        for checksum,(size,pages) in documents.items():
            connection.execute('INSERT INTO public.dentro_iaia_dossier_body VALUES (%s,%s) ON CONFLICT DO NOTHING',
                               (checksum,size))
            for number, page in enumerate(pages,1):
                connection.execute('''INSERT INTO public.dentro_iaia_dossier_page VALUES (%s,%s,%s,%s)
                    ON CONFLICT (content_digest,page) DO UPDATE SET text_content=excluded.text_content,issue=excluded.issue
                    WHERE dentro_iaia_dossier_page.text_content IS NULL''',
                    (checksum,number,page if page.strip() else None,None if page.strip() else 'native_text_missing'))
        for url,checksum in sorted(origins):
            connection.execute('INSERT INTO public.dentro_iaia_dossier_origin VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',
                               (candidate,url,checksum))
        connection.execute('''UPDATE public.dentro_iaia_contest_dossier SET state=%s,lease=NULL,
            attempts=attempts+1,issue=%s,report=%s,next_attempt=clock_timestamp()+interval '30 minutes'
            WHERE candidate_id=%s''',(state,issue,Jsonb(report),candidate))
    return state


def run_one(connection, artifacts, storage, policy):
    """Replay an admitted opening, then collect attachments from its approved source graph."""
    from pypdf.errors import PdfReadError
    from rebuild.evidence.storage import StorageError
    from rebuild.listings import daily_edition, daily_edition_store, daily_dou_continuation, daily_local_openings

    job = claim(connection)
    if job is None:
        return {'state':'idle'}
    candidate = job[0]
    try:
        work = daily_edition_store.read(connection,candidate)
        manifest = work['manifest']
        if digest(canonical(manifest)) != job[1]:
            raise ValueError('Dossier opening manifest changed')
        reader = daily_dou_continuation if work['source']=='dou' else daily_local_openings
        result = reader.replay(manifest['capture'],daily_edition._restore_artifacts(storage,artifacts,manifest))
        article = result['article_text']
        notice = {'url':work['candidate']['source_url'],'sha256':digest(article.encode()),
                  'text':article[:100000],'locator':{'candidate_id':candidate}}
        report, documents, origins = collect(notice,policy,work['day'],storage)
        if len(article)>len(notice['text']):
            report['status'] = 'incomplete'
            report['gaps'].append({'url':notice['url'],'reason':'Opening link scan exceeded text budget'})
    except (OSError,ValueError,StorageError,PdfReadError) as error:
        return {'state':finish(connection,job,None,{},set(),issue=str(error)[:240]),'candidate_id':candidate}
    report['opening_text'] = article
    return {'state':finish(connection,job,report,documents,origins),
            'candidate_id':candidate,'documents':len(documents)}


def main():
    """Run one dossier claim or poll the existing PostgreSQL queue."""
    import argparse
    import json
    from pathlib import Path
    from rebuild.blind.handoff_trust import validate_policy
    from rebuild.listings import runner

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts',required=True,type=Path)
    parser.add_argument('--policy',required=True,type=Path)
    parser.add_argument('--interval',type=int)
    args = parser.parse_args()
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
