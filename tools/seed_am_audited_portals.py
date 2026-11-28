"""Bind state auditor portal assignments to the exact Amazonas issuer and current period."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import gzip
import json
from pathlib import Path
import re
from time import monotonic
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from rebuild.core.text import normalized
from rebuild.core.urls import canonical_url
from rebuild.inventory.am_institution_referrals import mastheads
from rebuild.inventory.municipal_portals import issuer_in_title
from rebuild.listings.national_source_leads import INVENTORY
from rebuild.listings.range_http import _one_request
from rebuild.transport.bodies import retain
from rebuild.core.html import node_text, parse_referral_html
from tools.seed_am_institution_referrals import HOST, KINDS, page, register


ROOT = 'https://www.tceam.tc.br/?page_id=88739'


def _dataset(raw, identifier):
    pattern = rb'<script id="' + identifier + rb'" type="application/json">(.+?)</script>'
    blocks = re.findall(pattern, raw, re.S)
    if len(blocks) != 1:
        raise ValueError('tce_am_directory_missing_or_ambiguous')
    return json.loads(blocks[0])


def _active(period, year):
    if period in ('', str(year)):
        return True
    span = re.fullmatch(r'(20\d\d) a (20\d\d)', period)
    return bool(span and int(span[1]) <= year <= int(span[2]))


def proposals(raw, towns, year, directory_hash):
    """Read the current cycle and give dated auditor corrections priority over old links."""
    data, revised = _dataset(raw, b'dadosPntp'), _dataset(raw, b'linksAtualizados')
    roles = {'Executivo': 'executive', 'Legislativo': 'legislative'}
    for row in data['ugs']:
        if len(row) != 12 or row[0] != year or str(row[4]) not in towns:
            continue
        branch = roles.get(data['poderes'][row[2]])
        city = towns[str(row[4])]
        if not branch or not issuer_in_title(KINDS[branch]+' de '+city, row[1]):
            continue
        reported = data['links'].get(str(row[9]), ['', ''])
        if len(reported) != 2:
            continue
        fix = revised.get(row[10], {})
        urls = [fix.get('s', reported[0])]
        urls.extend([url for url, period in fix['p'] if _active(period, year)] if 'p' in fix else [reported[1]])
        for raw_url in dict.fromkeys(u for u in urls if u):
            try:
                url = canonical_url(raw_url if '://' in raw_url else 'https://'+raw_url)
            except ValueError:
                continue
            parts = urlsplit(url)
            tenant = parts.hostname == HOST and re.fullmatch(r'/p/[a-z0-9-]+/?', parts.path)
            direct = parts.hostname.endswith(('.am.gov.br', '.am.leg.br')) and parts.path == '/'
            if parts.query or not (tenant or direct):
                continue
            yield {'scope': f'municipal:{branch}:13:{row[4]}', 'authority': KINDS[branch]+' de '+city,
                   'url': url, 'directory_url': ROOT, 'directory_sha256': directory_hash,
                   'seed_basis': 'state_auditor_referral', 'assessment_id': str(row[9]), 'cycle': year,
                   'portal_type': 'hosted_transparency' if tenant else 'government_site'}


def verify_render(row, url, checksum, receipt, evidence):
    """Check the bounded browser's final government origin and rendered issuer heading."""
    if (row['portal_type'] != 'government_site' or receipt.get('url') != url
            or not isinstance(receipt.get('html'), str) or not 0 < len(receipt['html']) <= 3*1024*1024):
        raise ValueError('audited_browser_origin_unverified')
    raw = receipt['html'].encode()
    dom = parse_referral_html(raw)
    titles = [node_text(n) for n in dom.nodes if n['tag'] in ('title','h1','h2') and len(node_text(n)) < 300]
    if not any(issuer_in_title(row['authority'], text) for text in titles):
        raise ValueError('audited_browser_issuer_unverified')
    return {**row, 'url':url, 'representation':'browser_rendered', 'static_portal_sha256':checksum,
            'captured_portal_sha256':retain(evidence, raw)}


def verify(row, evidence, renderer=None):
    """Check the live portal's own title and keep hosted routes inside their exact tenant."""
    document, result, checksum = page(row['url'], evidence)
    tenant = row['portal_type'] == 'hosted_transparency'
    if tenant and result.rstrip('/') != row['url'].rstrip('/'):
        raise ValueError('municipal_transparency_tenant_changed')
    titles = [normalized(node_text(n)) for n in document.nodes if n['tag'] in ('title', 'h1', 'h2')
              and len(node_text(n)) < 300]
    if not tenant:
        titles.extend(mastheads(document, result))
    if not any(issuer_in_title(row['authority'], t) for t in titles):
        if renderer and not tenant and document.scripts and len(document.nodes) < 100:
            return verify_render(row, result, checksum, renderer(result), evidence)
        raise ValueError('audited_portal_identity_unverified')
    return {**row, 'url': result, 'captured_portal_sha256': checksum}


def candidates(accepted, proposals, held):
    """Retain official but unreachable referrals as leads without granting a registry row."""
    rows = [{**row, 'portal_validation':'live_issuer'} for row in accepted]
    rows.extend({**row, 'portal_validation':'directory_only', 'gap': held[row['url']]}
                for row in proposals if row['url'] in held)
    return sorted(rows, key=lambda r: (r['scope'], r['portal_validation'] != 'live_issuer', r['portal_type'], r['url']))


def browser_render(endpoint, url):
    """Render a qualified candidate through the operator's existing bounded browser worker."""
    from urllib.request import Request, urlopen
    request = Request(endpoint.rstrip('/')+'/render', data=json.dumps({'url':url}).encode(),
                      headers={'Content-Type':'application/json'})
    with urlopen(request, timeout=60) as response:
        raw = response.read(4*1024*1024 + 1)
    if len(raw) > 4*1024*1024:
        raise ValueError('audited_browser_capture_too_large')
    return json.loads(raw)


def main():
    """Capture and verify one whole state directory without broadening any hosted route."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--register', action='store_true')
    parser.add_argument('--browser-endpoint', help='Existing internal browser service for otherwise unverified JS shells')
    args = parser.parse_args()
    today = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    args.evidence.mkdir(parents=True, exist_ok=True)
    response = _one_request(ROOT, 'GET', None, {}, 4*1024*1024, monotonic()+30, contexts={})
    if response.url != ROOT or response.status != 200:
        raise ValueError('tce_am_source_unavailable')
    checksum = retain(args.evidence, response.raw)
    with gzip.open(INVENTORY) as stream:
        towns = {t['ibge_id']:t['name'] for t in json.load(stream)['municipalities'] if t['uf'] == 'AM'}
    seeds = list(proposals(response.raw, towns, today.year, checksum))
    accepted, held = [], {}
    renderer = (lambda url: browser_render(args.browser_endpoint, url)) if args.browser_endpoint else None
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {pool.submit(verify, row, args.evidence, renderer): row for row in seeds}
        for task, row in jobs.items():
            try:
                accepted.append(task.result())
            except (ValueError, OSError) as error:
                held[row['url']] = str(error)[:100]
    rows = candidates(accepted, seeds, held)
    args.output.write_bytes(gzip.compress(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode(), mtime=0))
    registered = None
    if args.register:
        from rebuild.institutions.sync import connect
        with connect() as db:
            registered = register(db, accepted, today)
    print(json.dumps(dict(proposals=len(seeds), accepted=len(accepted), held=held, registered=registered)))


if __name__ == '__main__':
    main()
