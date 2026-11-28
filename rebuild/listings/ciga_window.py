"""Prove all publication dates in one official CIGA entity search."""

from rebuild.listings import range_ciga, source_ciga
from rebuild.transport.http import MIB
from rebuild.transport.bodies import retain

MAX_PAGES = 12
MAX_BYTES = 8 * MIB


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
        expected,rows=range_ciga.verified_rows(r,root,label,start,end)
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
