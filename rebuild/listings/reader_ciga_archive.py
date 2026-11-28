"""Reconstruct an individually archived CIGA publication from two official sources."""

from datetime import date
import json
from urllib.parse import parse_qsl, urlencode, urlsplit

from rebuild.core.encoding import canonical, digest
from rebuild.listings import ciga_open_data, range_ciga, reader_ciga, source_ciga
from rebuild.listings.range_handoff import _body
from rebuild.listings.range_http import MIB, Response
from rebuild.listings.reader_capture import capture
from rebuild.core.html import node_text, resolved_links


def verified_listing(payload, item, directory, target):
    """Bind an archive ID to a dated row reached from its enrolled issuer's search."""
    issuer = reader_ciga.authority(target)
    manifest = json.loads(_body(directory, payload['issuer_window_sha256'], 3 * MIB))
    root, act, stamp = target['url'], item['url'], payload['day']
    if payload.get('ciga_parent_search') is True:
        return historical_listing(manifest, item, directory, target, issuer)
    start, end = (date.fromisoformat(manifest[key]) for key in ('start', 'end'))
    if (manifest.get('protocol') != 'ciga_complete_window_v1' or
            (manifest['root'], manifest['issuer'], manifest['acts'].get(act)) != (root, issuer, stamp)
            or not start <= date.fromisoformat(stamp) <= end or not 0 <= (end - start).days <= 30
            or not 1 <= len(manifest['pages']) <= 12):
        raise ValueError('Official issuer window does not identify this archived act')
    query = source_ciga.search_url(root, start, end)
    url = query
    for number, page in enumerate(manifest['pages'], 1):
        if not url or page['url'] != url:
            raise ValueError('CIGA issuer listing continuation differs from the official portal')
        listing = Response(url, _body(directory, page['sha256'], 3 * MIB), 200, {})
        _, rows = range_ciga.verified_rows(listing, root, issuer, start, end)
        if (stamp, act) in rows:
            titles = [node_text(n) for n, u in resolved_links(source_ciga.ciga_html(listing), url) if u == act
                      and any(p['tag'] == 'h4' for p in n['parents'])]
            if len(titles) != 1 or not titles[0] or page['sha256'] != item['listing_sha256']:
                raise ValueError('CIGA publisher title or containing page changed')
            return dict(id=act.rsplit('/', 1)[-1], title=titles[0], issuer=issuer, date=stamp,
                        url=act, listing_sha256=page['sha256'])
        url = range_ciga._next_page(listing, query, number)
    raise ValueError('Verified issuer search has no row for this archived act')


def historical_listing(manifest, item, directory, target, issuer):
    """Recheck the candidate's own dated row in a year-bounded parent search."""
    from datetime import datetime
    root, query, act = target['url'], manifest['query'], item['url']
    if manifest['root'] != root or manifest['issuer'] != issuer or manifest['scope'] != target['root']['scope']:
        raise ValueError('Historical CIGA search issuer differs from its enrollment')
    fields = dict(parse_qsl(urlsplit(query).query))
    start, end = (datetime.strptime(fields[k], '%d/%m/%Y').date() for k in ('dataInicial','dataFinal'))
    expected = root + '&' + urlencode({'q':'concurso','dataInicial':fields['dataInicial'],'dataFinal':fields['dataFinal']})
    if (query != expected or not 0 <= (end-start).days <= 366 or not start <= date.fromisoformat(item['date']) <= end
            or not 1 <= len(manifest['pages']) <= 80):
        raise ValueError('Historical CIGA parent search differs from the enrolled issuer or dates')
    _body(directory, manifest['root_sha256'], 3 * MIB)
    url = query
    for number, page in enumerate(manifest['pages'], 1):
        if page['url'] != url:
            raise ValueError('Historical CIGA search continuation has no publisher link')
        listing = Response(url, _body(directory, page['sha256'], 3 * MIB), 200, {})
        html = source_ciga.ciga_html(listing)
        if not range_ciga._issuer_heading(html, root, issuer):
            raise ValueError('Historical search did not confirm the registered issuer')
        if (item['date'],act) in source_ciga._rows(listing,issuer,start.isoformat(),end.isoformat()):
            names = [node_text(n) for n,u in resolved_links(html,url) if u == act and any(p['tag']=='h4' for p in n['parents'])]
            if len(names)!=1 or page['sha256'] != item['listing_sha256']:
                raise ValueError('Historical CIGA opening has conflicting dated listing evidence')
            return dict(id=act.rsplit('/',1)[-1],title=names[0],issuer=issuer,date=item['date'],url=act,
                        listing_sha256=page['sha256'])
        url = range_ciga._next_page(listing,query,number)
    raise ValueError('Historical CIGA search has no matching dated original')


def reconstruct(payload, item, directory, target):
    """Replay the issuer listing and official monthly package before using the individual XHTML."""
    if (item.get('original_format') != 'publisher_embedded_xhtml' or item.get('date') != payload['day']
            or item not in payload.get('original_documents', ()) or item not in payload.get('publications', ())):
        raise ValueError('Expected an individually retained publisher XHTML original')
    listing = verified_listing(payload, item, directory, target)
    day = date.fromisoformat(payload['day'])
    dataset_sha = payload['ciga_dataset_sha256']
    package = json.loads(_body(directory, dataset_sha, 3 * MIB))
    slug = day.strftime('domsc-publicacoes-de-%m-%Y')
    if package.get('success') is not True or package['result']['name'] != slug:
        raise ValueError('Missing dated official CIGA package')
    prefix = ciga_open_data.ORIGIN + '/api/3/action/package_show?id='
    known = {prefix+slug, prefix+package['result']['id']}
    urls = {r['url'] for r in payload['requests'] if r.get('sha256') == dataset_sha and r.get('url') in known}
    if len(urls) != 1:
        raise ValueError('Ambiguous or missing CIGA dataset retrieval')
    api, = urls
    capture(payload['requests'], api, directory, checksum=dataset_sha)
    selected = [r for r in ciga_open_data.resources(package['result'], day, day) if r['url'] == item['resource_url']]
    if len(selected) != 1:
        raise ValueError('CIGA package did not advertise a unique resource')
    resource = selected[0]
    parents, sha, response = capture(payload['requests'], resource['url'], directory,
                                     checksum=item['doc_sha256'], limit=ciga_open_data.MAX_ZIP)
    if api not in parents:
        raise ValueError('CIGA ZIP did not originate from the monthly package')
    result = ciga_open_data.verify_act(listing, {**resource, 'sha256': sha}, response.raw)
    if (result['title'] != item['title'] or result['source_row_sha256'] != item['source_row_sha256']
            or result['original_url'] != item['original_url']
            or result['text_sha256'] != item['page_text_sha256']
            or result['original_xhtml_sha256'] != item['original_xhtml_sha256']):
        raise ValueError('Retained CIGA act differs from the official archive row')
    _body(directory, result['original_xhtml_sha256'], 16 * MIB)
    if _body(directory, result['text_sha256'], 16 * MIB) != result['text'].encode():
        raise ValueError('CIGA extract differs from the individually archived act')
    proof = [target['root']['scope'], payload['issuer_window_sha256'], listing, api, dataset_sha, sha,
             result['source_row_sha256'], result['original_xhtml_sha256']]
    # The Diário distributes this exact per-act XHTML inside its ZIP. Cite the act's
    # own public identifier and keep its individual bytes addressable for offline reading.
    return listing['issuer'], result['text'], dict(url=listing['url'], document_digest=item['original_xhtml_sha256'],
                                                  proof_id=digest(canonical(proof)))
