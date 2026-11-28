"""Verify one terminal public organizer section via its reviewed ASMX script and first page."""

from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
import re
import time
from urllib.parse import urljoin

from rebuild.blind.handoff import _StaticHandoffHTML, _edition_identities
from rebuild.blind.handoff_card import card_headings
from rebuild.core.text import normalized
from rebuild.blind.handoff_pdf_limits import HTML_BYTES
from rebuild.blind.handoff_transport import validate_hops
from rebuild.blind.handoff_trust import edge_allowed, scope_for
from rebuild.core.urls import canonical_url
from rebuild.transport.spool import transfer_deadline
from rebuild.transport.http import PublicHTTPS
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest
from rebuild.core.urls import source_url


_PROFILES = Path(__file__).with_name('handoff_asmx_profiles.json')
_RESOURCE_BYTES = 256 * 1024
_PROBE_SECONDS = 20


class _ScriptReferences(HTMLParser):
    def __init__(self, text, url):
        super().__init__(convert_charrefs=True)
        self.url, self.scripts = url, []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attributes):
        if tag == 'base':
            raise ValueError('Organizer root has an alternate URL base')
        if tag == 'script':
            sources = [value for name,value in attributes if name=='src']
            if sources and (len(sources)!=1 or not sources[0]):
                raise ValueError('Organizer script reference is ambiguous')
            if sources:
                self.scripts.append(urljoin(self.url,sources[0]))


def _profile(name, policy, event, issuer, edition):
    if (not isinstance(name,str) or not isinstance(issuer,str) or not re.fullmatch('[a-z0-9-]{1,40}',issuer)
            or not isinstance(edition,str) or not re.fullmatch(r'[1-9][0-9]{0,3}/[0-9]{4}',edition)):
        raise ValueError('A reviewed organizer profile and issuer edition are required')
    profile = decode(_PROFILES.read_bytes()).get(name)
    if profile is None:
        raise ValueError('Unknown reviewed ASMX profile')
    root = profile['final_root']
    for key in ('root','script','endpoint'):
        url = source_url(profile[key])
        if url.netloc!=source_url(root).netloc or url.query or scope_for(policy,profile[key])!=scope_for(policy,root):
            raise ValueError('ASMX resources must preserve the exact organizer origin and route scope')
    if source_url(event).query or edge_allowed(policy,root,event)['kind']!='organizer':
        raise ValueError('The selected event must have explicit organizer authority')
    return profile


def _has_issuer(value, issuer):
    return re.search(r'(?<![a-z0-9])'+re.escape(issuer)+r'(?![a-z0-9])',normalized(value)) is not None


def _root_binding(policy, profile, receipt, event, issuer, edition):
    validate_hops(receipt,profile['root'],policy,redirects='navigation')
    raw = receipt.get('raw')
    if (receipt['url']!=profile['final_root'] or receipt['content_type']!='text/html'
            or not isinstance(raw,bytes) or not 0<len(raw)<=HTML_BYTES or digest(raw)!=receipt.get('sha256')):
        raise ValueError('ASMX proof requires the exact hashed organizer homepage')
    text = raw.decode('utf-8')
    parsed = _StaticHandoffHTML(text)
    roots = [node for node in parsed.nodes if node['attrs'].get('id')==profile['section_id']]
    if len(roots)!=1:
        raise ValueError('Reviewed organizer section is missing or ambiguous')
    section, = roots
    controls = [node['attrs'].get('id') for node in parsed.nodes if any(parent is section for parent in node['parents'])]
    if any(controls.count(identity)!=1 for identity in profile['control_ids']):
        raise ValueError('Reviewed organizer pagination controls changed')
    if _ScriptReferences(text,profile['final_root']).scripts.count(profile['script'])!=1:
        raise ValueError('Organizer root does not embed one exact reviewed application script')
    links = [urljoin(profile['final_root'],node['attrs']['href']) for node in parsed.links
             if any(parent is section for parent in node['parents'])]
    cards = [(urljoin(profile['final_root'],url),title) for url,title in card_headings(parsed)
             if _has_issuer(title,issuer) and edition in _edition_identities(title)]
    if links.count(event)!=1 or len(cards)!=1 or cards[0][0]!=event or _edition_identities(cards[0][1])!={edition}:
        raise ValueError('Organizer root lacks one exact matching reviewed event card')
    return normalized(cards[0][1])


def _request(profile):
    # Read the page that includes the initial static card. The browser uses index 1
    # when appending the rest of that same page to the card already on screen.
    return {'pagina':1,'tamanhoPagina':profile['page_size'],'indice':0}


def _bounded_body(response, deadline, media):
    length = response.getheader('Content-Length')
    content_type = response.getheader('Content-Type','')
    if (response.status!=200 or content_type.split(';',1)[0].strip().lower() not in media
            or response.getheader('Content-Encoding') not in (None,'identity')
            or length is not None and (not re.fullmatch('[0-9]{1,9}',length) or int(length)>_RESOURCE_BYTES)):
        raise ValueError('ASMX resource needs a direct bounded identity-encoded success')
    body = bytearray()
    while time.monotonic()<deadline:
        amount = response.read1(min(65536,_RESOURCE_BYTES+1-len(body)))
        if not amount:
            break
        body.extend(amount)
        if len(body)>_RESOURCE_BYTES:
            raise ValueError('ASMX response exceeds its exact byte limit')
    if time.monotonic()>=deadline or response.length not in (None,0) or not body or (
            length is not None and int(length)!=len(body)):
        raise ValueError('ASMX response is incomplete or exceeded its deadline')
    return bytes(body),content_type


def _read(connection_factory, url, method, deadline, *, body, media, referrer):
    parsed = source_url(url)
    remaining = deadline-time.monotonic()
    if remaining<=0:
        raise TimeoutError('ASMX observation deadline exceeded')
    connection = connection_factory(parsed.hostname,timeout=min(8,remaining))
    try:
        headers = {'Accept-Encoding':'identity','User-Agent':'Dentro-handoff/1','Referer':referrer}
        if method=='POST':
            headers.update({'Content-Type':'application/json','Accept':'application/json',
                            'Origin':'https://'+parsed.netloc,'X-Requested-With':'XMLHttpRequest'})
        with transfer_deadline(connection,deadline) as remember:
            connection.request(method,parsed.path,body=body,headers=headers)
            remember()
            with connection.getresponse() as response:
                data,content_type = _bounded_body(response,deadline,media)
    finally:
        connection.close()
    return {'url':url,'method':method,'status':200,'request_sha256':None if body is None else digest(body),
            'content_type':content_type,'retrieved_at':datetime.now(timezone.utc).isoformat(),
            'sha256':digest(data),'raw':data}


def _resource(receipt, url, method, request, media):
    raw,content = receipt.get('raw'),receipt.get('content_type')
    if (not isinstance(raw,bytes) or not 0<len(raw)<=_RESOURCE_BYTES or digest(raw)!=receipt.get('sha256')
            or (receipt.get('url'),receipt.get('method'),receipt.get('status'),receipt.get('request_sha256'))!=
               (url,method,200,request) or not isinstance(content,str) or len(content)>256
            or content.split(';',1)[0].strip().lower() not in media):
        raise ValueError('Stored ASMX resource does not match its exact request receipt')
    return raw


def _contest(item, profile):
    if type(item) is not dict or (item.get('Situacaosite'),item.get('Visivelsite'))!=(profile['state'],profile['visible']):
        raise ValueError('Organizer inventory row is outside the reviewed public section')
    try:
        code,title,issuer,edition = (item[key] for key in ('Codigo','Nomesite','NomeFantasiaEntidade','Nomeedital'))
        url = item['CamposMultiLinguagem']['URL']['ValorPortugues']
    except (KeyError,TypeError) as error:
        raise ValueError('Organizer inventory needs the exact public event fields') from error
    if (type(code) is not int or code<1
            or any(not isinstance(text,str) or not 1<=len(text)<=256 or not text.isprintable()
                   for text in (title,issuer,edition))):
        raise ValueError('Malformed public organizer event fields')
    if canonical_url(url)!=url:
        raise ValueError('Public organizer event URL is not canonical HTTPS')
    return {'code':code,'title':title,'issuer':issuer,'edition':edition.strip(),'url':url}


def _edition_key(value):
    match = re.fullmatch(r'([0-9]{1,8})\s*/\s*([0-9]{4})',value)
    if match is None or not 1 <= int(match[1]) <= 9999:
        raise ValueError('Organizer issuer row lacks an unambiguous edition')
    return f'{int(match[1])}/{match[2]}'


def _inventory(profile, raw, root_title, event, issuer, edition):
    envelope = decode(raw)
    if type(envelope) is not dict or set(envelope)!={'d'} or not isinstance(envelope['d'],str):
        raise ValueError('Exact ASMX JSON inventory envelope required')
    rows = decode(envelope['d'].encode())
    if type(rows) is not list or not 0<len(rows)<profile['page_size']:
        raise ValueError('ASMX first page does not establish a terminal matching section')
    items = [_contest(item,profile) for item in rows]
    for field in ('code','url'):
        if len({item[field] for item in items})!=len(items):
            raise ValueError('Duplicate event identity in the organizer inventory')
    candidates = []
    for item in items:
        same_issuer = _has_issuer(item['issuer']+' '+item['title'],issuer)
        matches = same_issuer and (_edition_key(item['edition'])==edition or edition in _edition_identities(item['title']))
        if item['url']==event or matches:
            candidates.append(item)
    first = items[0]
    if (candidates!=[first] or first['url']!=event or normalized(first['title'])!=root_title
            or not _has_issuer(first['issuer'],issuer) or _edition_key(first['edition'])!=edition):
        raise ValueError('ASMX inventory differs from the exact first event or contains a same-edition sibling')
    return first,len(items)


def _check_order(root, script, inventory):
    recorded = [item.get('retrieved_at') for item in (root,script,inventory)]
    if any(not isinstance(value,str) or not 20<=len(value)<=40 for value in recorded):
        raise ValueError('Bounded UTC ASMX receipt timestamps required')
    stamps = [datetime.fromisoformat(item) for item in recorded]
    if (any(stamp.utcoffset()!=timedelta(0) for stamp in stamps) or stamps!=sorted(stamps)
            or stamps[-1]-stamps[0]>timedelta(seconds=_PROBE_SECONDS)):
        raise ValueError('ASMX receipts must come from the same bounded UTC observation')


def _verify(profile, heading, root, script, inventory, event, issuer, edition):
    _resource(script,profile['script'],'GET',None,{'application/javascript','text/javascript'})
    if script['sha256']!=profile['script_sha256']:
        raise ValueError('Organizer application script changed after review')
    raw = _resource(inventory,profile['endpoint'],'POST',digest(canonical(_request(profile))),{'application/json'})
    _check_order(root,script,inventory)
    item,count = _inventory(profile,raw,heading,event,issuer,edition)
    return {'section':profile['section'],'event':item,'observed_rows':count,'terminal_page':1,
            'root_sha256':root['sha256'],'script_sha256':script['sha256'],'inventory_sha256':inventory['sha256']}


def verify_first_page(name, policy, root, script, inventory, *, event, issuer, edition):
    """Verify retained receipts for a single reviewed terminal organizer section."""
    if any(type(receipt) is not dict for receipt in (root,script,inventory)):
        raise ValueError('Exact root, script and inventory receipts required')
    profile = _profile(name,policy,event,issuer,edition)
    heading = _root_binding(policy,profile,root,event,issuer,edition)
    return _verify(profile,heading,root,script,inventory,event,issuer,edition)


def observe_first_page(name, policy, root, *, event, issuer, edition, connection_factory=PublicHTTPS):
    """Read a pinned application script and one read-only inventory page for an exact official root."""
    if not callable(connection_factory):
        raise ValueError('Bounded HTTPS source transport required')
    profile = _profile(name,policy,event,issuer,edition)
    heading = _root_binding(policy,profile,root,event,issuer,edition)
    deadline = time.monotonic()+_PROBE_SECONDS
    script = _read(connection_factory,profile['script'],'GET',deadline,body=None,
                   media={'application/javascript','text/javascript'},referrer=profile['final_root'])
    if script['sha256']!=profile['script_sha256']:
        raise ValueError('Organizer application script changed after review')
    inventory = _read(connection_factory,profile['endpoint'],'POST',deadline,body=canonical(_request(profile)),
                      media={'application/json'},referrer=profile['final_root'])
    return {'proof':_verify(profile,heading,root,script,inventory,event,issuer,edition),
            'script':script,'inventory':inventory}
