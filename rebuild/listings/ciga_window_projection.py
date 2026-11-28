"""Project verified CIGA open-data publications through the existing dated intake."""
from collections import defaultdict
from datetime import date
import json
from pathlib import Path
import re

from rebuild.core.encoding import canonical, digest
from rebuild.listings import ciga_open_data as data, range_store
from rebuild.transport.http import MIB, Response
from rebuild.transport.bodies import retain
from rebuild.listings.range_handoff import _body
from rebuild.listings.range_ciga import _next_page, verified_rows
from rebuild.core.html import node_text, resolved_links
from rebuild.listings.source_ciga import ciga_html, search_url

# This only queues verification. A mention inside procurement or an old appointment cannot admit a contest.
_LEAD = re.compile(r'\b(?:concursos?\s+p[úu]blicos?|candidatos?\s+(?:aprovad|classificad|convocad)'
                   r'|processo\s+seletivo|edital\s+(?:de\s+)?(?:chamamento|convoca[çc][aã]o))',re.I)


def listing_rows(proof, bodies):
    """Reconcile every act against the actual verified issuer listing, including its printed title."""
    found = {}
    first,last = (date.fromisoformat(proof[k]) for k in ('start','end'))
    query = current = search_url(proof['root'],first,last)
    if proof.get('protocol')!='ciga_complete_window_v1' or not 1<=len(proof['pages'])<=12:
        raise ValueError('Expected a bounded official search')
    for index,p in enumerate(proof['pages'],1):
        if p['url']!=current:
            raise ValueError('Issuer window pagination changed')
        r = Response(p['url'], _body(bodies,p['sha256'],2*MIB),200,{})
        total, rows = verified_rows(r,proof['root'],proof['issuer'],date.fromisoformat(proof['start']),
                                   date.fromisoformat(proof['end']))
        current = _next_page(r,query,index)
        if total != proof['total']:
            raise ValueError('Official listing total changed')
        titles = {url:node_text(node) for node,url in resolved_links(ciga_html(r),r.url)
                  if any(parent['tag']=='h4' for parent in node['parents'])}
        for day,url in rows:
            if url in found or not titles.get(url):
                raise ValueError('Ambiguous issuer window act')
            found[url] = dict(id=url.rsplit('/',1)[1], date=day, issuer=proof['issuer'],
                              url=url, title=titles[url], listing_sha256=p['sha256'])
    if current or {u:r['date'] for u,r in found.items()} != proof['acts'] or len(found)!=proof['total']:
        raise ValueError('Issuer window and dated acts differ')
    return found


def _retained_act(row, resource, kind, issue, raw, bodies):
    p = data.row_proof(row,resource,kind,issue,raw)
    xhtml = raw['texto'].encode()
    text = p['text']
    if not text.strip():
        raise ValueError('Structured original has no readable text')
    doc = dict(kind='ciga_open_data', url=row['url'], date=row['date'], title=row['title'],
               original_format='publisher_embedded_xhtml', original_xhtml_sha256=retain(bodies,xhtml),
               page_text_sha256=retain(bodies,text.encode()), doc_sha256=resource['sha256'],
               resource_url=resource['url'], listing_sha256=row['listing_sha256'],
               source_row_sha256=p['source_row_sha256'], original_url=p['original_url'],edition_url=issue)
    return doc, bool(_LEAD.search(row['title']+'\n'+text))


def match_resources(listed, resources, bodies):
    """Read each ZIP once and withhold conflicting or missing publication bodies."""
    items, conflicts = {}, set()
    for res in sorted(resources,key=lambda r:r['url']):
        raw = _body(bodies,res['sha256'],data.MAX_ZIP)
        for kind,issue,record in data.archive_rows(res,raw):
            key = data.DOM + '/atos/' + str(record['codigo'])
            if key not in listed:
                continue
            try:
                doc,lead = _retained_act(listed[key],res,kind,issue,record,bodies)
            except ValueError:
                conflicts.add(key)
                continue
            if key in items:
                prior = items[key][0]
                if any(prior[k]!=doc[k] for k in ('source_row_sha256','original_url','edition_url','page_text_sha256')):
                    conflicts.add(key)
            else:
                items[key] = doc,lead
    return {k:v for k,v in items.items() if k not in conflicts}


def payload_for_day(target, manifest, day, listed, items, resources, descriptor, *, missing_intervals=()):
    """Record all publisher text and send only competition leads to ordinary signed intake."""
    urls = sorted(u for u,r in listed.items() if r['date']==day.isoformat())
    if not urls:
        raise ValueError('A positive window day is required')
    docs = [items[u][0] for u in urls if u in items]
    missing = [u for u in urls if u not in items]
    publications = [items[u][0] for u in urls if u in items and items[u][1]]
    used = {doc['resource_url'] for doc in docs}
    selected = [r for r in sorted(resources,key=lambda r:r['url']) if r['url'] in used]
    requests = [descriptor]+[dict(url=r['url'],parent=descriptor['url'],method='GET',status=200,
                                 sha256=r['sha256']) for r in selected]
    return dict(root=target['root'],root_url=target['url'],adapter=target['profile']['adapter'],
                day=day.isoformat(),state='partial' if missing or missing_intervals else 'checked', issuer_window_sha256=manifest,
                ciga_dataset_sha256=descriptor['sha256'],ciga_dataset_url=descriptor['url'],ciga_resources=selected,
                requests=requests,editions=[],original_documents=docs,publications=publications,
                archive_coverage=[dict(date=day.isoformat(),status='issuer_window_open_data',
                                       range_sha256=manifest,listed=len(urls),read=len(docs))],
                gaps=([dict(url=u,reason='Official structured original is missing or conflicts') for u in missing]
                      +[dict(url=u,reason='Publisher resource interval was not acquired') for u in missing_intervals]))


def _window_rows(db, first, last):
    return db.execute("""SELECT DISTINCT ON (s.schedule_key) s.schedule_key,s.target,w.evidence_sha256
        FROM public.dentro_iaia_source_recheck_schedule s JOIN public.dentro_iaia_archive_window w
        ON w.schedule_key=s.schedule_key AND w.revision=encode(sha256(convert_to(
            jsonb_build_array(s.target->'root',s.target->'url',s.target->'profile')::text,'UTF8')),'hex')
        WHERE s.enabled AND s.kind='range' AND s.target#>>'{profile,protocol}'='ciga-entity-daily'
          AND w.first_day=%s AND w.last_day=%s AND w.state='complete'
        ORDER BY s.schedule_key,w.attempt DESC""",(first,last)).fetchall()


def project(db, first, last, bodies, descriptor, archive_receipts):
    """Replay a closed publisher window against retained official package and ZIP receipts."""
    if not isinstance(bodies,Path) or type(first) is not date or type(last) is not date or not 0<=(last-first).days<=30:
        raise ValueError('Expected a retained body directory and up to 31 days')
    package=json.loads(_body(bodies,descriptor['sha256'],4*MIB))['result']
    if (descriptor['url']!=data.ORIGIN+'/api/3/action/package_show?id='+package['name'] or
            descriptor['method']!='GET' or descriptor['status']!=200):
        raise ValueError('Missing official CIGA dataset receipt')
    specs={r['url']:r for r in data.resources(package,first,last)}
    resources=[]
    for r in archive_receipts:
        if specs.get(r['url'])!={k:v for k,v in r.items() if k!='sha256'}:
            raise ValueError('Resource does not match the official CIGA package')
        resources.append(r)
    missing_by_day=defaultdict(list)
    for url in sorted(specs.keys()-{r['url'] for r in resources}):
        missing_by_day[specs[url]['day']].append(url)
    windows, listed = [], {}
    for key,target,manifest in _window_rows(db,first,last):
        p=json.loads(_body(bodies,manifest,8*MIB))
        if (p['root'],p['issuer'],p['start'],p['end'])!=(target['url'],target['profile']['entity_label'],str(first),str(last)):
            raise ValueError('Archived window conflicts with the current source')
        rows=listing_rows(p,bodies)
        if rows.keys() & listed.keys():
            raise ValueError('Act appears under multiple publishers in one window')
        listed.update(rows); windows.append((key,target,manifest,rows))
    items=match_resources(listed,resources,bodies)
    counts=defaultdict(int)
    for key,target,manifest,rows in windows:
        for stamp in sorted(set(r['date'] for r in rows.values())):
            day=date.fromisoformat(stamp)
            payload=payload_for_day(target,manifest,day,rows,items,resources,descriptor,
                                    missing_intervals=missing_by_day.get(stamp,()))
            _commit_day(db,key,target,manifest,day,payload)
            counts[payload['state']+'_dates']+=1
            counts['processed_acts']+=len(payload['original_documents'])
            counts['publication_leads']+=len(payload['publications'])
    return dict(counts,listed_acts=len(listed))


def _commit_day(db,key,target,manifest,day,payload):
    from rebuild.listings.reader_intake import verified_target
    root=target['root']
    identity=digest(canonical([root,target['url'],target['profile'],day.isoformat()]))
    run=digest(canonical(['ciga-structured-window-v1',manifest,payload]))
    verified_target(db,root['id'],day,identity,payload)
    result=range_store.commit(db,run,root['id'],day,1,identity,payload)
    # This ledger is a resumable pointer to the immutable receipt. Replaying a crash between writes repairs it.
    if payload['state']=='checked':
        db.execute("""INSERT INTO public.dentro_iaia_archive_catchup(schedule_key,revision,
             publication_day,attempt,outcome,terminal,run_id,receipt_digest)
             SELECT %s,%s,%s,0,'checked',true,%s,%s WHERE EXISTS
             (SELECT 1 FROM public.dentro_iaia_archive_window WHERE schedule_key=%s
              AND evidence_sha256=%s AND state='complete') ON CONFLICT DO NOTHING""",
                   (key,manifest,day,run,result[2],key,manifest))


def project_capture(db, bodies, capture):
    """Apply a retained official package capture to already enumerated issuer windows."""
    first,last = (date.fromisoformat(capture[k]) for k in ('first','last'))
    descriptor = dict(url=capture['package_url'], sha256=capture['package_sha256'],
                      method='GET', status=200, parent=None)
    receipts=[]
    for row in capture['resources']:
        if row.get('package_sha256')!=descriptor['sha256']:
            raise ValueError('Resource receipt belongs to another CIGA dataset')
        receipts.append({k:v for k,v in row.items() if k!='package_sha256'})
    return project(db,first,last,bodies,descriptor,receipts)


if __name__ == '__main__':
    import argparse
    from rebuild.institutions.sync import connect
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture',type=Path,required=True)
    parser.add_argument('--bodies',type=Path,required=True)
    args=parser.parse_args()
    with connect() as connection:
        print(json.dumps(project_capture(connection,args.bodies,json.loads(args.capture.read_bytes()))))
