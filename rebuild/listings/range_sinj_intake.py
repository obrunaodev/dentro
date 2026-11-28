"""Derive and replay signed-intake candidates from one verified SINJ edition."""

from datetime import date
from pathlib import Path
import re
from time import monotonic
from urllib.parse import urlencode

from rebuild.core.text import normalized
from rebuild.core.encoding import digest
from rebuild.listings import sinj_authorizations, sinj_followups, source_sinj_archive
from rebuild.listings.range_content import PUBLICATION, _pdf_text
from rebuild.transport.http import MAX_RESPONSE
from rebuild.transport.bodies import retain


def territory(profile):
    """Resolve the authority configured for admission on this archive."""
    uf = profile.get('signed_executive_uf')
    if not isinstance(uf, str) or not re.fullmatch('[0-9]{2}', uf):
        raise ValueError('No reviewed SINJ signed intake authority')
    return dict(level='state', power='executive', jurisdiction_uf=uf, jurisdiction_city=None)


def collect(proof, pages, profile):
    """Derive only evidence this journal reader and authority can sign."""
    return {'official_acts': list(sinj_authorizations.collect(proof, pages, territory(profile))),
            'official_sinj_followups': list(sinj_followups.collect(proof, pages))}


def replay(payload, item, directory, category):
    """Reproduce the exact candidate from the retained original PDF."""
    from rebuild.listings.date_range import _bounded_json, roots_and_profiles
    from rebuild.listings.pilot_schedule import PROFILES, ROOTS

    root, url, profile = roots_and_profiles(ROOTS, PROFILES, [payload['root']['id']])[0]
    policy = _bounded_json(ROOTS)
    scope = territory(profile)
    if (payload['root'] != root or payload['root_url'] != url or profile['adapter'] != 'sinj'
            or policy['scope_bindings'][root['scope']] != [{'level': 'state', 'uf': scope['jurisdiction_uf']}]
            or policy['branch_bindings'][root['branch']] != ['executive']):
        raise ValueError('SINJ checkpoint has a different official root')
    source = item['source'] if category == 'official_acts' else {
        'url': item['edition_url'], 'document_digest': item['edition_sha256']}
    checksum = source['document_digest']
    editions = [row for row in payload['editions'] if row['edition_url'] == source['url']
                and row['edition_sha256'] == checksum and row['date'] == payload['day']]
    if len(editions) != 1 or not re.fullmatch('[a-f0-9]{64}', checksum):
        raise ValueError('SINJ candidate lacks a unique edition receipt')
    proof = {key: value for key, value in editions[0].items() if key not in ('page_text_sha256', 'pages')}
    raw = _verify_capture(payload, proof, profile, source, directory)
    pages = _pdf_text(raw, monotonic() + 30)
    if item not in collect(proof, pages, profile)[category]:
        raise ValueError('SINJ candidate could not be reproduced')
    return item if category == 'official_acts' else (item, territory(profile))


def _verify_capture(payload, proof, profile, source, directory):
    from rebuild.listings.source_sinj_archive import _editions, _index, _launch

    directory_url = payload['root_url']
    day = date.fromisoformat(payload['day'])

    def retained(url, checksum):
        if not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum) or not any(
                row['url'] == url and row['status'] == 200 and row['method'] == 'GET'
                and row['sha256'] == checksum for row in payload['requests']):
            raise ValueError('SINJ source has no matching successful capture')
        raw = (Path(directory) / checksum).read_bytes()
        if digest(raw) != checksum:
            raise ValueError('SINJ source capture differs from its digest')
        return raw

    index, download, key = _launch(retained(directory_url, proof['directory_sha256']).decode(),
                                   directory_url, profile['journal'])
    month = _index(index, key, day)
    entries = _editions(retained(month, proof['index_sha256']), profile['journal'], day, day)
    if not any(number == proof['number'] and kind == proof['edition_type']
               and download + '?' + urlencode({'id_file': identity}) == source['url']
               for number, identity, kind in entries.get(day, ())):
        raise ValueError('SINJ source does not match the retained monthly index')
    return retained(source['url'], source['document_digest'])


def scan_sinj(root, day, fetch, profile, deadline):
    """Keep edition provenance and page leads for exact-date act verification."""
    result = {'editions': [], 'publications': [], 'gaps': []}

    def request(url, _deadline):
        return fetch(url, parent=None if url == root else root, limit=MAX_RESPONSE)

    config = {'url': root, 'journal': profile['journal'], 'masthead': profile['masthead'],
              'regular_filename': profile.get('regular_filename')}
    try:
        for proof,pages in source_sinj_archive.scan(config,fetch.directory,deadline,request,(day,day)):
            text_hash = retain(fetch.directory,'\f'.join(pages).encode())
            result['editions'].append({**proof,'page_text_sha256':text_hash,'pages':len(pages)})
            if 'signed_executive_uf' in profile:
                for key, items in collect(proof, pages, profile).items():
                    result.setdefault(key, []).extend(items)
            for page,text in enumerate(pages,1):
                source = {'url':proof['edition_url'],'date':day.isoformat(),'page':page}
                if not text.strip():
                    result['gaps'].append({**source,'reason':'native_pdf_text_missing'})
                elif PUBLICATION.search(normalized(text)):
                    result['publications'].append({**source,'kind':'page_lead','pdf_sha256':proof['edition_sha256'],
                                                   'page_text_sha256':text_hash})
    except (KeyError, OSError, ValueError) as error:
        result['gaps'].append({'url':root,'reason':str(error)[:240]})
    return result
