"""Acquire dated acts from municipal Diário article archives."""

from datetime import datetime
import json
import re
from urllib.parse import urlsplit

from rebuild.core.text import dates, normalized
from rebuild.listings.range_content import PUBLICATION
from rebuild.listings.range_http import retain
from rebuild.listings.range_local_diary import _html
from rebuild.core.html import node_text, resolved_links


def listed(response, root):
    """Read dates from each act's own publisher card and check the link date."""
    page = _html(response)
    expected = re.escape(root.rstrip('/')) + r'/([0-9]{2}-[0-9]{2}-[0-9]{4})/[1-9][0-9]*/[^/?#]+'
    entries = {}
    for node, url in resolved_links(page,response.url):
        if not (match := re.fullmatch(expected,url)):
            continue
        card = next((p for p in reversed(node['parents'])
                     if 'news-box' in (p['attrs'].get('class') or '').split()),None)
        if card is None:
            continue
        stamp = datetime.strptime(match[1],'%d-%m-%Y').date().isoformat()
        labels = {node_text(n) for n in page.nodes if 'news-meta' in (n['attrs'].get('class') or '').split()
                  and any(p is card for p in n['parents'])}
        if len(labels)!=1 or dates(next(iter(labels)))!={stamp}:
            raise ValueError('Municipal Diário card and article URL disagree on date')
        entries.setdefault(url,stamp)
    if not entries:
        raise ValueError('Municipal Diário has no verified article cards')
    if list(entries.values()) != sorted(entries.values(),reverse=True):
        raise ValueError('Municipal Diário listing is not in publication date order')
    return entries


def _identity(response, root, day, profile):
    articles=[]
    for raw in re.findall(rb'<script\s+type="application/ld\+json">([^<]+)</script>',response.raw):
        article=json.loads(raw)
        if isinstance(article,dict) and article.get('@type')=='Article':
            articles.append(article)
    if len(articles)!=1:
        raise ValueError('Municipal act has no unique Article identity')
    article,=articles
    publisher=article.get('publisher') or {}
    entity=article.get('mainEntityOfPage') or {}
    if (entity.get('@id')!=response.url or article.get('datePublished')!=day
            or normalized(article.get('articleSection',''))!='diario oficial'
            or normalized(publisher.get('name','')) not in profile['publisher_names']
            or urlsplit(publisher.get('url','')).netloc!=urlsplit(root).netloc):
        raise ValueError('Municipal original has wrong URL, date or issuer')
    return article


def original_text(response, root, day, profile):
    """Bind public article metadata to the visible original and its exact issuer."""
    article=_identity(response,root,day,profile)
    page=_html(response)
    classes=lambda node: (node['attrs'].get('class') or '').split()
    details=[node for node in page.nodes if 'news-details' in classes(node)]
    if len(details)!=1:
        raise ValueError('Municipal act has no unique original content')
    children=[n for n in page.nodes if any(p is details[0] for p in n['parents'])]
    stamps=[dates(node_text(n)) for n in children if 'news-meta' in classes(n)]
    titles=[normalized(node_text(n)) for n in children if 'titulo-publicacao' in classes(n)]
    texts=[node_text(n) for n in children if 'new-txt' in classes(n)]
    if (stamps!=[{day}] or titles!=[normalized(article['headline'])] or len(texts)!=2
            or not re.search(profile['issuer_pattern'],normalized(texts[1][:8000]))):
        raise ValueError('Municipal act body does not confirm its visible title, date and issuer')
    return texts[1]


def _dated_cards(root, stamp, fetch, result):
    seen = set()
    current, parent, upper = root, None, None
    for page_number in range(1,5):
        listing = fetch(current,parent=parent)
        if listing.url != current:
            raise ValueError('Municipal Diário archive URL changed')
        page = listed(listing,root)
        if upper is not None and max(page.values()) > upper or seen & page.keys():
            raise ValueError('Municipal Diário pages overlap or move backward')
        upper = min(page.values())
        seen.update(page)
        result['archive_coverage'].append({'date':stamp,'sha256':retain(fetch.directory,listing.raw)})
        yield from ((url,current) for url,day in page.items() if day==stamp)
        if upper < stamp:
            return
        following = root+'?pagina='+str(page_number+1)
        advertised = {url for node,url in resolved_links(_html(listing),current)
                      if any('pagination' in (p['attrs'].get('class') or '').split() for p in node['parents'])}
        if following not in advertised:
            break
        parent,current = current,following
    result['gaps'].append({'url':root,'date':stamp,'reason':'municipal_article_listing_boundary_unproven'})


def scan(root, day, fetch, profile):
    """Acquire the exact publication day and retain its original HTML and text."""
    stamp=day.isoformat()
    result={'editions':[],'publications':[],'gaps':[],'original_documents':[],'archive_coverage':[]}
    for url,parent in _dated_cards(root,stamp,fetch,result):
        try:
            response=fetch(url,parent=parent)
            if response.url!=url:
                raise ValueError('Municipal original redirected')
            body=original_text(response,root,stamp,profile)
        except (OSError,ValueError,KeyError,TypeError,AttributeError) as error:
            result['gaps'].append({'url':url,'date':stamp,'reason':str(error)[:240]})
            continue
        proof={'date':stamp,'url':url,'kind':'html_article','document_sha256':retain(fetch.directory,response.raw),
               'text_sha256':retain(fetch.directory,body.encode())}
        result['original_documents'].append(proof)
        if PUBLICATION.search(normalized(body[:60000])):
            result['publications'].append(proof)
    return result
