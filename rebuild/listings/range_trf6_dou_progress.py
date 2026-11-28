"""Capture and replay scoped TRF6 progress from exact DOU and court evidence."""
from datetime import date
import re
import time

from rebuild.core.text import dates, normalized
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.core.encoding import canonical, digest
from rebuild.listings.daily_dou_article import article_url
from rebuild.listings.daily_dou_continuation import _native_page
from rebuild.listings.daily_dou_page_scope import printed_tokens, tokens, windows
from rebuild.listings.range_dou_authorizations import _replay_listing, _request
from rebuild.listings.range_dou_pages import _locator, capture_page
from rebuild.listings.range_handoff import _body
from rebuild.transport.http import Response
from rebuild.transport.bodies import retain
from rebuild.listings.range_trf6_dou_court import (
    BENEFICIARY, ISSUER, JUDGE_STAGE, STAFF_RESULT, identity, resolve_copy,
)


PROOF_TYPE = 'trf6-dou-recruitment-progress-v1'
ROOT = 'https://www.gov.br/pt-br/servicos/acessar-o-diario-oficial-da-uniao'
_SIGNED = re.compile(r'edital de ([0-9]{1,2} de [a-z]+ de [0-9]{4})')
_NUMBERED = re.compile(r'edital n[ºo.]\s*([1-9][0-9]{5,9})')
_NOTICE_LIMIT = 8


def _lead(publication):
    if publication.get('section') != 'DO3' or publication.get('issuer') != ISSUER:
        return None
    title = normalized(publication['title'])
    if heading := _SIGNED.fullmatch(title):
        return 'magistrates', heading
    if heading := _NUMBERED.fullmatch(title):
        return 'staff', heading
    return None


def _progress(owned, publication, day, family, heading):
    title = normalized(publication['title'])
    body = owned.removeprefix(title).strip()
    if family == 'magistrates':
        section = (r'(?:[ivxlcdm]+|[0-9]+[ºo]) concurso publico para provimento de cargos de '
                   r'juiz federal substituto(?: e de juiza federal substituta)?(?: do trf6| da 6[ªa] regiao)?')
        match = re.match(section + f' ({JUDGE_STAGE}) (?:a desembargadora|o desembargador) federal ', body)
        signed, = dates(heading[1])
        act = identity(' '.join(publication['title'].upper().split()), signed)
    else:
        match = re.match(f'({STAFF_RESULT}) o presidente do tribunal regional federal da 6[ªa] regiao, ', body)
        # Some numbered SEI notices print no signing date. Use a separate identity
        # kind with the verified publication date so it cannot collide with signed acts.
        act = identity('EDITAL Nº ' + heading[1], day.isoformat(), kind='edital-sem-data')
    if match is None:
        raise ValueError('TRF6 notice scope does not establish recruitment progress')
    return act, match[1]


def _certified(publication, day, owned, fetch):
    edition, page = _locator(publication)

    def read(url, allowed, _deadline, *, max_bytes):
        response = fetch(url, parent=publication['listing_url'], limit=max_bytes, timeout=8)
        return {'requested_url': url, 'url': response.url, 'hops': [{'url': url, 'status': response.status}],
                'content_type': response.headers.get('content-type', '').partition(';')[0].strip().lower(),
                'sha256': digest(response.raw), 'raw': response.raw}

    receipt, _ = capture_page(day, edition, page, fetch.deadline, read)
    native, _ = printed_tokens(_native_page(receipt['raw'], fetch.deadline))
    prefix = tokens(owned)[:24]
    # A long exact start includes the heading, recruitment subject and beginning
    # of the notice. A matching title on an adjacent act or in a citation fails.
    if len(prefix) != 24 or sum(phrase == prefix for _, phrase in windows(native, len(prefix))) != 1:
        raise ValueError('Certified DOU page does not corroborate a unique TRF6 recruitment notice')
    return receipt['url'], receipt['sha256']


def _derive(publication, day, listing_digest, fetch, lead):
    article_url(publication)
    family, heading = lead
    copy_url, copy_sha, owned, opening = resolve_copy(fetch, publication['listing_url'], publication, day, family, heading)
    act, stage = _progress(owned, publication, day, family, heading)
    if opening['signed_on'] >= act['signed_on']:
        raise ValueError('TRF6 notice does not follow its exact opening')
    pdf_url, pdf_sha = _certified(publication, day, owned, fetch)
    material = owned.encode()
    proof = {'type': PROOF_TYPE, 'publication_id': publication['publication_id'],
             'listing_url': publication['listing_url'], 'listing_digest': listing_digest,
             'article_url': publication['url'], 'copy_url': copy_url, 'copy_sha256': copy_sha,
             'certified_url': pdf_url, 'certified_sha256': pdf_sha}
    proof_id = digest(canonical(proof))
    evidence = {'identity': act, 'published_on': day.isoformat(), 'references': [opening],
                'beneficiary': BENEFICIARY.copy(), 'lifecycle': None,
                'source': {'url': publication['url'], 'document_digest': digest(material), 'proof_id': proof_id},
                'facts': {'official_evidence_type': PROOF_TYPE, 'official_heading': publication['title'],
                          'official_progress': stage, 'official_issuer': publication['issuer'],
                          'official_locator': publication['locator'], 'official_section': publication['section']}}
    validate_evidence(evidence)
    return evidence, {'proof_id': proof_id, **proof}, material


def capture_trf6_progress(result, day, fetch):
    """Append certified, court-corroborated notices to the ordinary official-act intake."""
    disputed = {gap['publication_id'] for gap in result['gaps'] if 'publication_id' in gap}
    leads = [(row, lead) for row in result['publications']
             if row.get('publication_id') not in disputed and (lead := _lead(row)) is not None]
    if len(leads) > _NOTICE_LIMIT:
        result['gaps'].append({'stage': PROOF_TYPE, 'reason': 'TRF6 progress notice budget exceeded'})
        return result
    for row, lead in leads:
        try:
            listing = _request(fetch.receipts, row['listing_url'])
            evidence, proof, material = _derive(row, day, listing['sha256'], fetch, lead)
            retain(fetch.directory, material)
        except (ValueError, OSError) as error:
            result['gaps'].append({'publication_id': row['publication_id'], 'url': row['url'],
                                   'stage': PROOF_TYPE, 'reason': str(error)[:240]})
            continue
        result['official_acts'].append(evidence)
        result['official_act_proofs'].append(proof)
    return result


class _Retained:
    def __init__(self, requests, bodies, certified_url):
        self.requests = requests
        self.bodies = bodies
        self.certified_url = certified_url
        self.deadline = time.monotonic() + 45

    def __call__(self, url, *, parent, limit=3 * 1024 * 1024, timeout=None):
        rows = [row for row in self.requests if row['url'] == url and row['parent'] == parent]
        row = _request(rows, url, parent=parent)
        raw = _body(self.bodies, row['sha256'], limit)
        medium = 'application/pdf' if url == self.certified_url or url.lower().endswith('.pdf') else 'text/html'
        return Response(url, raw, 200, {'content-type': medium})


def replay_trf6_progress(result, evidence, bodies):
    """Verify the exact archive navigation, opening reference and certified DOU notice again."""
    if result.get('root_url') != ROOT or result['root']['id'] != 'federal-publication-discovery':
        raise ValueError('TRF6 progress requires the reviewed DOU root')
    proof_id = evidence['source']['proof_id']
    proofs = [proof for proof in result['official_act_proofs'] if proof.get('proof_id') == proof_id]
    if len(proofs) != 1 or proofs[0].get('type') != PROOF_TYPE:
        raise ValueError('TRF6 progress requires a unique typed proof')
    proof, = proofs
    if any(gap.get('publication_id') == proof['publication_id'] for gap in result['gaps']):
        raise ValueError('The retained DOU publication is disputed')
    day, bodies = date.fromisoformat(result['day']), bodies.resolve()
    publication = _replay_listing(result, day, proof, bodies)
    lead = _lead(publication) if publication is not None else None
    if lead is None:
        raise ValueError('The exact retained DOU listing does not establish a TRF6 progress lead')
    fetch = _Retained(result['requests'], bodies, proof['certified_url'])
    derived, observed, material = _derive(publication, day, proof['listing_digest'], fetch, lead)
    if derived != evidence or observed != proof or material != _body(bodies, derived['source']['document_digest'], 1024 * 1024):
        raise ValueError('The retained TRF6 DOU progress proof does not replay exactly')
    return derived
