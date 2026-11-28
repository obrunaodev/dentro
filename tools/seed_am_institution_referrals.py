"""Capture exact government-site referrals from Amazonas' municipal transparency roster."""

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


HOST = 'transparenciamunicipalaam.org.br'
ROSTERS = {'executive': 'prefeituras', 'legislative': 'camaras'}
KINDS = {'executive': 'Prefeitura Municipal', 'legislative': 'Câmara Municipal'}


def page(url, evidence):
    cutoff = monotonic()+18
    original = urlsplit(url).hostname.removeprefix('www.')
    for _ in range(3):
        response = _one_request(url, 'GET', None, {}, 3*1024*1024, cutoff, contexts={})
        if response.status == 200:
            return parse_referral_html(response.raw), url, retain(evidence, response.raw)
        if response.status not in (301, 302, 303, 307, 308) or not response.headers.get('location'):
            break
        url = canonical_url(response.headers['location'], url)
        if urlsplit(url).hostname.removeprefix('www.') != original:
            break
    raise ValueError('directory_or_portal_unavailable')


def roster(branch, towns, evidence):
    """Match association roster captions to a municipality only within Amazonas."""
    directory, url, checksum = page(f'https://{HOST}/{ROSTERS[branch]}', evidence)
    prefix = 'prefeitura de ' if branch == 'executive' else 'camara de '
    for a in directory.links:
        label = normalized(node_text(a))
        town = towns.get(label.removeprefix(prefix))
        if not town or not label.startswith(prefix):
            continue
        link = canonical_url(a['attrs']['href'], url)
        if urlsplit(link).hostname == HOST and re.fullmatch(r'/p/[a-z0-9-]+', urlsplit(link).path):
            yield branch, town, link, label, url, checksum


def issuer(referral, evidence):
    branch, town, route, label, index, index_hash = referral
    profile, url, checksum = page(route, evidence)
    if label not in {normalized(node_text(n)) for n in profile.nodes if n['tag'] == 'h1'}:
        raise ValueError('local_profile_identity_missing')
    targets = {canonical_url(a['attrs']['href'], url) for a in profile.links
               if normalized(node_text(a)) == 'site institucional'}
    targets = [target for target in targets if urlsplit(target).hostname.endswith(('.am.gov.br', '.am.leg.br'))]
    if len(targets) != 1:
        raise ValueError('government_site_referral_missing_or_ambiguous')
    portal, site, site_hash = page(targets[0], evidence)
    titles = [normalized(node_text(n)) for n in portal.nodes if n['tag'] in ('title', 'h1', 'h2')
              and len(node_text(n)) < 300]
    titles.extend(mastheads(portal, site))
    authority = KINDS[branch] + ' de ' + town['name']
    if not any(issuer_in_title(authority, title) for title in titles):
        raise ValueError('government_portal_identity_unverified')
    return {'scope': f"municipal:{branch}:13:{town['ibge_id']}", 'authority': authority, 'url': site,
            'directory_url': url, 'directory_sha256': checksum, 'index_url': index, 'seed_basis': 'association_member_site',
            'index_sha256': index_hash, 'captured_portal_sha256': site_hash}


def register(connection, rows, today):
    """Write fresh, verified portal observations without replaying same-day routes."""
    from rebuild.listings.source_url_registry import _record
    from rebuild.core.encoding import digest
    added = []
    for row in rows:
        with connection.transaction():
            connection.execute('SELECT pg_advisory_xact_lock(1313093)')
            if connection.execute("""SELECT 1 FROM public.dentro_iaia_official_source_history
                WHERE scope=%s AND kind='orgao' AND url=%s AND observed_on=%s LIMIT 1""",
                (row['scope'], row['url'], today)).fetchone():
                continue
            proof = {**row, 'root': row['url'], 'root_sha256': row['captured_portal_sha256'],
                     'verification': 'official_directory_and_live_portal'}
            _record(connection, [row['scope']], 'orgao', 'discovery:'+digest(row['url'].encode()),
                    today, row['url'], proof)
            added.append(row['scope'])
    return added


def main():
    """Build a bounded roster capture and retain the actual responses by content hash."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--register', action='store_true')
    args = parser.parse_args()
    args.evidence.mkdir(parents=True, exist_ok=True)
    with gzip.open(INVENTORY) as stream:
        towns = {normalized(t['name']): t for t in json.load(stream)['municipalities'] if t['uf'] == 'AM'}
    referrals = {r[2]: r for b in ROSTERS for r in roster(b, towns, args.evidence)}
    rows, held = [], {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {pool.submit(issuer, ref, args.evidence): url for url, ref in referrals.items()}
        for job, url in jobs.items():
            try:
                rows.append(job.result())
            except (OSError, ValueError) as error:
                held[url] = str(error)[:100]
    rows.sort(key=lambda row: row['scope'])
    args.output.write_bytes(gzip.compress(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode(), mtime=0))
    registered = None
    if args.register:
        from rebuild.institutions.sync import connect
        with connect() as connection:
            registered = register(connection, rows, datetime.now(ZoneInfo('America/Sao_Paulo')).date())
    print(json.dumps({'verified':len(rows), 'registered':registered, 'held':held}, ensure_ascii=False))


if __name__ == '__main__':
    main()
