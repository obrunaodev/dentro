"""Prove all publication dates in one official CIGA entity search."""
from collections import Counter
import re

from rebuild.blind.handoff_html import normalized
from rebuild.listings import range_ciga, source_ciga
from rebuild.listings.range_http import MIB, retain
from rebuild.listings.scout_organizer import _links, _text

MAX_PAGES = 12
MAX_BYTES = 8 * MIB


def _total(page, label, start, end):
    filters = [normalized(_text(n)) for n in page.nodes if n['tag']=='li' and
               any(parent['attrs'].get('id')=='listaConsulta' for parent in n['parents'])]
    expected = ['entidade: '+normalized(label), 'a partir de: '+start.strftime('%d/%m/%Y'),
                'ate: '+end.strftime('%d/%m/%Y'), 'contendo os termos: *:*']
    if start==end:
        expected=['entidade: '+normalized(label),'data: '+start.strftime('%d/%m/%Y'),'contendo os termos: *:*']
    if Counter(filters)!=Counter(expected):
        raise ValueError('Official query did not echo the exact issuer, dates and unfiltered search')
    counts=[]
    for n in page.nodes:
        if n['tag']=='p' and 'quiet' in n['attrs'].get('class','').split():
            m=re.fullmatch(r'fo(?:i encontrada|ram encontradas) ([0-9]+) publica(?:cao|coes) para a seguinte pesquisa:',normalized(_text(n)))
            if m: counts.append(int(m[1]))
    if len(counts)!=1 or counts[0]>1200:
        raise ValueError('Official search total missing, ambiguous or above budget')
    return counts[0]


def _results(response, root, label, start, end):
    page=source_ciga.ciga_html(response)
    if not range_ciga._issuer_heading(page,root,label):
        raise ValueError('Publisher did not confirm the specific issuer')
    total=_total(page,label,start,end)
    headings=[url for n,url in _links(page,response.url) if any(p['tag']=='h4' for p in n['parents'])]
    rows=list(source_ciga._rows(response,label,start.isoformat(),end.isoformat()))
    if Counter(url for _,url in rows)!=Counter(headings) or len(set(headings))!=len(headings):
        raise ValueError('Unidentified, out-of-range, duplicate or wrong-issuer original row')
    message=any(n['tag']=='strong' and normalized(_text(n))=='nao encontramos nenhum resultado para sua consulta.'
                for n in page.nodes)
    if (total==0)!=message or (total>0)!=bool(rows):
        raise ValueError('Publisher total, rows and no-results message disagree')
    return total,rows


def inspect(target, start, end, fetch):
    """Return a complete dated act inventory only when every published row reconciles to the total."""
    profile=target['profile'];root=target['url'];label=profile['entity_label']
    if root!=source_ciga.entity_root(profile['entity_id']) or not 0 <= (end-start).days<=30:
        raise ValueError('Expected an exact verified entity and up to 31 days')
    landing=fetch(root,limit=MIB)
    if landing.url!=root or landing.status!=200:
        raise ValueError('Official entity landing page unavailable')
    query=source_ciga.search_url(root,start,end);url=query;parent=root
    pages=[];seen={};total=None;used=len(landing.raw)
    for index in range(1,MAX_PAGES+1):
        if used>=MAX_BYTES: raise ValueError('Official window response budget reached')
        r=fetch(url,parent=parent,limit=min(2*MIB,MAX_BYTES-used));used+=len(r.raw)
        if r.status!=200 or r.url!=url:
            raise ValueError('Official date window redirected')
        expected,rows=_results(r,root,label,start,end)
        if (total is not None and expected!=total) or any(link in seen for _,link in rows):
            raise ValueError('Publisher total changed or result duplicated across pages')
        total=expected;seen.update((link,day) for day,link in rows)
        pages.append({'url':url,'sha256':retain(fetch.directory,r.raw)})
        following=range_ciga._next_page(r,query,index)
        if following is None:
            if len(seen)!=total:
                raise ValueError('Pagination ended before every official result was accounted for')
            return {'protocol':'ciga_complete_window_v1','root':root,'issuer':label,
                    'start':start.isoformat(),'end':end.isoformat(),'total':total,'pages':pages,
                    'landing_sha256':retain(fetch.directory,landing.raw),'acts':dict(sorted(seen.items())),
                    'requests':len(fetch.receipts),'bytes':used}
        if len(seen)>=total: raise ValueError('Continuation exceeds official total')
        parent,url=url,following
    raise ValueError('Official pagination exceeded bounded window')
