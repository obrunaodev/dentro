"""Verify a published final result via the organizer expressly named in its opening."""
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.catalog.reader_numbered_parent import municipal_document_text
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_handoff import _body
from rebuild.listings.range_http import MIB
from rebuild.listings.reader_ciga_finality import _lines, _signature, finality_facts
from rebuild.listings.reader_municipal_opening import _municipal_issuer
from rebuild.listings.scout_organizer import _links, _parse_referral_html, _text


def _event_heading(node, parent):
    label = _text(node)
    if len(label) > 240:
        return False
    number, year = parent['identity']['identifier'].split('/')
    city, _ = _municipal_issuer(parent['beneficiary']['name'], 'legislative')
    text = normalized(label)
    return (re.search(r'\bcamara(?: municipal| legislativa)?(?: de vereadores)? d[aeo] '+re.escape(city)+r'\b', text)
            and re.findall(r'(?<!\d)0*(\d+)/([12]\d{3})\b', text) == [(number,year)])


def _attachment_row(tree, event_url, attachment):
    links = list(_links(tree, event_url))
    matches = set()
    for anchor, url in links:
        if url != attachment:
            continue
        for row in reversed(anchor['parents']):
            text = _text(row)
            if len(text) > 240:
                break
            if not dates(text):
                continue
            if sum(any(p is row for p in other['parents']) for other,_ in links) != 1:
                break
            match = re.fullmatch(r'(\d{2}/\d{2}/\d{4})\s+(homologa[çc][ãa]o (?:do |da )?'
                                 r'(?:resultado|classifica[çc][ãa]o) final)(?: download| baixar)?',text,re.I)
            if match:
                matches.add((next(iter(dates(match[1]))),match[2]))
            break
    if len(matches) != 1:
        raise ValueError('Event lacks one dated general final-result attachment row')
    return matches.pop()


def _event(receipt, parent, opening, directory):
    pages = receipt['pages']
    if not isinstance(pages,list) or not 2 <= len(pages) <= 8:
        raise ValueError('Expected bounded official organizer route')
    urls = [canonical_url(p['url']) for p in pages]
    printed = {canonical_url(u.rstrip('.,;)')) for u in re.findall(r'https?://[^\s<>"\x27]+', opening)}
    if (urls[0] not in printed or len(set(urls)) != len(urls)
            or any(urlsplit(u).netloc != urlsplit(urls[0]).netloc for u in urls)):
        raise ValueError('Event route is outside the organizer named by the retained opening')
    for index, page in enumerate(pages):
        tree = _parse_referral_html(_body(directory,page['sha256'],3*MIB))
        if index+1 < len(pages):
            edges = [a for a,u in _links(tree,urls[index]) if u==urls[index+1]]
            if not edges or (index+2==len(pages) and not any(
                    _event_heading(p,parent) for a in edges for p in (a,*reversed(a['parents'])))):
                raise ValueError('Organizer directory lacks a link for this exact opening')
        elif not any(n['tag'] in ('h1','h2','h3','h4','p') and _event_heading(n,parent) for n in tree.nodes):
            raise ValueError('Organizer event does not identify the same concurso')
    return _attachment_row(tree,urls[-1],canonical_url(receipt['attachment']['url']))


def replay_final_result(parent, receipt, directory):
    """Qualify an organizer’s original PDF against the signed opening and dated, linked event."""
    if not isinstance(receipt,dict) or set(receipt)!={'pages','attachment'}:
        raise ValueError('Expected retained organizer pages and original attachment')
    validate_evidence(parent)
    opening = municipal_document_text(_body(directory,parent['source']['document_digest'],16*MIB))
    day, title = _event(receipt,parent,opening,directory)
    file = receipt['attachment']
    raw = _body(directory,file['sha256'],16*MIB)
    if not raw.startswith(b'%PDF-'):
        raise ValueError('Expected the original organizer PDF')
    text = municipal_document_text(raw)
    identity = parent['identity']
    party = parent['beneficiary']
    city, _ = _municipal_issuer(party['name'],party['power'])
    signature = _signature(_lines(text),city,party['jurisdiction_uf'],day)
    if not signature:
        raise ValueError('The organizer PDF lacks a dated signature from the municipal authority')
    # A generic event label often repeats across two openings on the same day.
    act = dict(identity=dict(issuer_id=identity['issuer_id'],kind='publicacao',
               identifier=title+' — '+identity['identifier'],signed_on=signature[1]),
               references=[identity],beneficiary=parent['beneficiary'],lifecycle=None,published_on=day,
               source=dict(url=file['url'],document_digest=file['sha256'],
                           proof_id=digest(canonical([parent['source'],receipt]))),facts={})
    act['facts'] = finality_facts(parent,act,opening,text,title)
    if not act['facts']:
        raise ValueError('Original organizer PDF does not prove whole-concurso homologação')
    validate_evidence(act)
    return act
