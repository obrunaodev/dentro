"""Queue an earlier opening from a scoped issuer search without certifying the entire historical day."""
from datetime import date
import json
from urllib.parse import parse_qs, urlsplit

from rebuild.core.encoding import canonical, digest
from rebuild.listings import ciga_open_data as data, range_store
from rebuild.listings.ciga_window_projection import match_resources, payload_for_day
from rebuild.listings.range_ciga import _issuer_heading, _next_page
from rebuild.listings.range_handoff import _body
from rebuild.transport.http import MIB, Response
from rebuild.transport.bodies import retain
from rebuild.listings.reader_intake import verified_target
from rebuild.core.html import node_text, resolved_links
from rebuild.listings.source_ciga import _rows, ciga_html


def historical_rows(proof, bodies):
    """Follow the retained year search from the official council and validate every selected row."""
    root,query,issuer=proof['root'],proof['query'],proof['issuer']
    parts=urlsplit(query)
    root_parts=urlsplit(root)
    params=parse_qs(parts.query)
    if (parts._replace(query='')!=root_parts._replace(query='') or
            {k:v for k,v in params.items() if k not in ('q','dataInicial','dataFinal')}!=parse_qs(root_parts.query)
            or params.get('q')!=['concurso'] or proof.get('next') is not None):
        raise ValueError('Unverified historical council search or unfinished pagination')
    from datetime import datetime
    first,last=[datetime.strptime(params[k][0],'%d/%m/%Y').date() for k in ('dataInicial','dataFinal')]
    if not 0<=(last-first).days<=366 or not 1<=len(proof['pages'])<=30:
        raise ValueError('Historical council search exceeds its bounded year')
    home=Response(root,_body(bodies,proof['root_sha256'],2*MIB),200,{})
    if not _issuer_heading(ciga_html(home),root,issuer):
        raise ValueError('Historical root does not identify this issuer')
    found={}; current=query
    for n,page in enumerate(proof['pages'],1):
        if page['url']!=current:
            raise ValueError('Broken historical search pagination')
        listing=Response(current,_body(bodies,page['sha256'],3*MIB),200,{})
        tree=ciga_html(listing)
        if not _issuer_heading(tree,root,issuer):
            raise ValueError('Historical listing has a different issuer')
        titles={u:node_text(a) for a,u in resolved_links(tree,current) if any(p['tag']=='h4' for p in a['parents'])}
        dated={u:ds for ds,u in _rows(listing,issuer,str(first),str(last))}
        if titles.keys()!=dated.keys() or titles.keys() & found.keys():
            raise ValueError('Unidentified or duplicate historical result')
        for u,ds in dated.items():
            found[u]=dict(id=u.rsplit('/',1)[1],url=u,issuer=issuer,date=ds,title=titles[u],listing_sha256=page['sha256'])
        current=_next_page(listing,query,n)
    if current or set(found)!=set(proof['rows']):
        raise ValueError('Historical search differs from retained rows')
    return found


def project_parents(db, target, proof, bodies, descriptor, receipts):
    """Publish predecessor leads using official monthly records and scoped historical searches."""
    if (proof['root'],proof['issuer'],proof['scope'])!=(target['url'],target['profile']['entity_label'],target['root']['scope']):
        raise ValueError('Historical search does not match the enrolled council')
    listed=historical_rows(proof,bodies)
    if not listed or not receipts:
        return []
    days={r['day'] for r in receipts}
    package=json.loads(_body(bodies,descriptor['sha256'],4*MIB))['result']
    if descriptor['url'] not in {data.ORIGIN+'/api/3/action/package_show?id='+package[k] for k in ('id','name')}:
        raise ValueError('Unexpected predecessor dataset URL')
    allowed={r['url']:r for r in data.resources(package,date.fromisoformat(min(days)),date.fromisoformat(max(days)))}
    for r in receipts:
        if allowed.get(r['url'])!={k:v for k,v in r.items() if k!='sha256'}:
            raise ValueError('Resource outside the historical publisher dataset')
    manifest=retain(bodies,canonical(proof))
    items=match_resources(listed,receipts,bodies); queued=[]
    for u,(doc,lead) in items.items():
        if not lead:continue
        day=date.fromisoformat(doc['date'])
        payload=payload_for_day(target,manifest,day,{u:listed[u]},items,receipts,descriptor)
        payload.update(ciga_parent_search=True,state='partial',gaps=[dict(reason='Targeted historical predecessor search')],
                       archive_coverage=[dict(date=str(day),status='targeted_predecessor',source_url=u)])
        root=target['root'];identity=digest(canonical([root,target['url'],target['profile'],str(day)]))
        verified_target(db,root['id'],day,identity,payload)
        run=digest(canonical(['ciga-publisher-predecessor-v1',payload]))
        range_store.commit(db,run,root['id'],day,1,identity,payload)
        queued.append(dict(run_id=run,url=u,day=str(day),scope=root['scope']))
    return queued
