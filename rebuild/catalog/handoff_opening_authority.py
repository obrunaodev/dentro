"""Retain a verified notice-to-issuer handoff with issuer registry approval pending."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

from psycopg.types.json import Jsonb

from rebuild.blind.handoff import notice_urls
from rebuild.blind.handoff_transport import validate_hops
from rebuild.blind.handoff_trust import edge_allowed, scope_for
from rebuild.evidence.source import _resolve_metadata_locked
from rebuild.extraction.queue import StaleWork, _identity
from rebuild.core.encoding import canonical, digest
from rebuild.listings.range_gazettes import pdf_from_edition
from rebuild.listings.range_handoff import _body, MAX_RESPONSE
from rebuild.listings.range_store import _current_locked
from rebuild.institutions.sync import boundary
from rebuild.catalog.act_evidence import _origin
from rebuild.catalog.act_scope import _reviewer


@dataclass(frozen=True)
class RangeDay:
    """Nominate the exact current published range day receipt."""

    run_id: str
    root_id: str
    day: date
    attempt: int
    input_digest: str
    receipt_digest: str

    def key(self):
        """Return the persisted checkpoint identity and the two bound digests."""
        return (self.run_id,self.root_id,self.day,self.attempt,self.input_digest,self.receipt_digest)


def _day(reference):
    if (type(reference) is not RangeDay or type(reference.day) is not date or type(reference.attempt) is not int
            or reference.attempt not in (1,2) or not isinstance(reference.root_id,str)
            or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}',reference.root_id)):
        raise ValueError('Exact range day authority required')
    for value in (reference.run_id,reference.input_digest,reference.receipt_digest):
        _identity(value)


def _only(rows, reason):
    if len(rows)!=1:
        raise ValueError(reason)
    return rows[0]


def _reviewed_notice(notice):
    required = {'date','page','edition_id','checkpoint_sha256','page_raw_text_sha256','text_start','text_end'}
    locator = notice.get('locator') if isinstance(notice,dict) else None
    if not isinstance(locator,dict) or not required<=set(locator) or type(locator['page']) is not int:
        raise ValueError('Exact reviewed raw notice locator required')
    return notice


def _range_notice(payload, reference, notice):
    location = notice['locator']
    url, pdf = notice['url'],notice['sha256']
    if (payload['state']!='checked' or payload['root']['id']!=reference.root_id
            or payload['root']['kind'] not in ('publication_directory','publication_discovery_service')
            or urlsplit(payload['root_url']).hostname!=urlsplit(url).hostname
            or not payload['day']==location['date']==reference.day.isoformat()
            or location['checkpoint_sha256']!=reference.receipt_digest):
        raise ValueError('Notice is outside its checked publisher root, date or receipt')
    page, printed = location['page'],location['edition_id']
    edition = _only([row for row in payload['editions'] if row['id']==printed],'Exact printed edition required')
    part = _only([row for row in edition.get('pdf_parts',[edition]) if row['pdf_url']==url],
                 'Exact printed edition part required')
    lead = _only([row for row in payload['publications'] if row.get('kind')=='page_lead'
                 and (row['edition_id'],row['page'],row['url'],row['pdf_sha256'],row['date'])
                 ==(printed,page,url,pdf,location['date'])],'Exact printed page lead required')
    attachment = _only([row for row in payload['attachments'] if (row['url'],row['pdf_sha256'],row['page_text_sha256'])
                       ==(url,pdf,lead['page_text_sha256'])],'Exact page-lead attachment required')
    source = attachment['source_sha256']
    _identity(source)
    physical = page-part.get('pdf_page_offset',0)
    if (type(page) is not int or not 1<=physical<=attachment['pages'] or part['date']!=location['date']
            or not any((row['url'],row['sha256'],row['method'],row['status'])==(url,source,'GET',200)
                       for row in payload['requests'])):
        raise ValueError('Printed page has no successful exact archive receipt')
    return part, attachment, physical


def _notice_evidence(notice, part, attachment, physical):
    loc = notice['locator']
    raw = loc.get('page_raw_text_sha256')
    _identity(raw)
    start,stop,text = loc['text_start'],loc['text_end'],notice['text']
    if (type(start) is not int or type(stop) is not int or not 0<=start<stop<=1024*1024
            or not isinstance(text,str) or stop-start!=len(text) or len(text.encode())>4096):
        raise ValueError('Exact bounded reviewed raw page range required')
    return {'gazette_url':notice['url'],'edition_id':loc['edition_id'],'printed_page':loc['page'],
            'part_page_offset':part.get('pdf_page_offset',0),'physical_page':physical,
            'archive_sha256':attachment['source_sha256'],'pdf_sha256':attachment['pdf_sha256'],
            'raw_page_sha256':raw,'character_range':[start,stop],'excerpt_sha256':digest(text.encode())}


def _verify_print(bodies, page_bytes, notice, part, summary):
    if not isinstance(bodies,Path) or type(page_bytes) is not bytes or not 0<len(page_bytes)<=1024*1024:
        raise ValueError('Bounded original archive and reviewed text bytes required')
    raw = page_bytes.decode('utf-8')
    start,stop = summary['character_range']
    if digest(page_bytes)!=summary['raw_page_sha256'] or raw[start:stop]!=notice['text']:
        raise ValueError('Reviewed excerpt differs from its precise raw page range')
    pdf = pdf_from_edition(_body(bodies.resolve(),summary['archive_sha256'],MAX_RESPONSE),part)
    if digest(pdf)!=summary['pdf_sha256']:
        raise ValueError('Retained decoded gazette PDF differs')
    page = str(summary['physical_page'])
    extracted = subprocess.run(['pdftotext','-f',page,'-l',page,'-raw','-','-'],input=pdf,
                               capture_output=True,check=True,timeout=30).stdout
    # Poppler versions can place whitespace differently. The reviewed bytes still own the exact range.
    if len(extracted)>1024*1024:
        raise ValueError('Re-extracted original page exceeds its text budget')
    original = ''.join(extracted.decode('utf-8').split())
    if original!=''.join(raw.split()):
        raise ValueError('Reviewed raw page differs from the full original physical page')
    excerpt = ''.join(notice['text'].split())
    if not excerpt or original.count(excerpt)!=1:
        raise ValueError('The original physical page does not select one exact reviewed excerpt')
    return [len(raw[:start].encode()),len(raw[:stop].encode())]


def _issuer_path(connection, scan_id, receipt, publication, notice, policy, pages):
    roots = {entry['url'] for entry in notice_urls(notice['text']) if not entry['error']}
    url, path = receipt['source_url'], []
    scope = scope_for(policy,url)
    if scope['kind']!='institution' or scope_for(policy,notice['url'])['kind']!='notice' or roots!=set(pages):
        raise ValueError('Exact printed roots and an original issuer attachment required')
    for depth,kind in ((2,'document'),(1,'event'),(0,None)):
        rows = connection.execute('''SELECT page_number,body_digest,discovery_evidence->'task',discovery_evidence->'receipt'
            FROM public.dentro_iaia_listing_page WHERE scan_id=%s AND source_url=%s
              AND jsonb_typeof(discovery_evidence->'receipt')='object' LIMIT 2''',(scan_id,url)).fetchall()
        page,checksum,task,transport = _only(rows,'One successful exact C issuer task is required')
        validate_hops(transport,url,policy)
        parent = task['parent']
        if (task.get('url')!=url or task.get('issuer_bound') is not True or task.get('kind')!=kind or task.get('depth')!=depth
                or transport['url']!=url or transport.get('sha256')!=checksum or edge_allowed(policy,parent,url)!=scope):
            raise ValueError('C receipt task is outside its exact issuer-bound parent path')
        if depth==2 and (page,checksum,task.get('document_id'),task.get('date'))!=(receipt['receipt_page'],
                receipt['document_digest'],publication,notice['locator']['date']):
            raise ValueError('The original dated issuer document differs from the current receipt')
        path.append({'url':url,'parent':parent,'page':page,'body_sha256':checksum})
        url = parent
    if url!=notice['url'] or path[-1]['url'] not in roots:
        raise ValueError('Issuer homepage was not a reviewed printed root')
    return list(reversed(path))


def _binding(connection, origin_id, reference):
    current = _current_locked(connection,reference.run_id,reference.root_id,reference.day)
    if current is None or current[:3]!=reference.key()[3:]:
        raise StaleWork('Range day attempt or receipt is no longer current')
    origin = connection.execute('''SELECT source_key,listing_key,publication_id,item_digest,content_digest
        FROM public.dentro_iaia_public_document_origin WHERE origin_id=%s''',(origin_id,)).fetchone()
    if origin is None:
        raise ValueError('Existing D1 issuer origin required')
    version = _resolve_metadata_locked(connection,*origin[:4])
    binding,provenance = _origin(connection,version,origin_id,origin[4])
    inputs, = connection.execute('SELECT inputs FROM public.dentro_iaia_listing_scan WHERE scan_id=%s',
                                  (version.scan_id,)).fetchone()
    route, = connection.execute('''SELECT policy FROM public.dentro_iaia_listing_route
        WHERE source_key=%s AND listing_key=%s''',origin[:2]).fetchone()
    if inputs['adapter']!='handoff-v1' or route['adapter']!='handoff-v1':
        raise ValueError('Opening source qualification requires handoff-v1')
    handoff = inputs['handoff']
    notice = _reviewed_notice(handoff['notice'])
    if route['authority_url']!=notice['url']:
        raise ValueError('Active route does not identify this gazette authority')
    part,attachment,physical = _range_notice(current[3],reference,notice)
    print_evidence = _notice_evidence(notice,part,attachment,physical)
    path = _issuer_path(connection,version.scan_id,provenance['current_receipt'],version.publication,
                        notice,handoff['policy'],inputs['pages'])
    evidence = {'notice':print_evidence,'handoff':{'source_key':version.source,'receipt_binding':binding,
                'issuer_path':path,**provenance}}
    return evidence,notice,part


def _identity_for(origin_id, reference, evidence):
    return digest(canonical([1,origin_id,reference.key()[:2],reference.day.isoformat(),reference.key()[3:],evidence]))


def _stored(connection, identity):
    return connection.execute('''SELECT origin_id,range_run_id,root_id,publication_day,attempt,input_digest,
        receipt_digest,evidence,issuer_state FROM public.dentro_iaia_handoff_opening_authority WHERE qualification_id=%s''',
                              (identity,)).fetchone()


def _result(identity, row):
    day = {'run_id':row[1],'root_id':row[2],'publication_day':row[3].isoformat(),'attempt':row[4],
           'input_digest':row[5],'receipt_digest':row[6]}
    return {'qualification_id':identity,'origin_id':row[0],'range_day':day,'evidence':row[7],
            'status':row[8],'fact_approval':False}


def record(connection, origin_id, reference, bodies, raw_page, reviewer, reason):
    """Verify and append an exact original issuer source path with registry authority pending."""
    boundary(connection)
    _identity(origin_id)
    _day(reference)
    _reviewer(reviewer,reason)
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        original = _binding(connection,origin_id,reference)
    immutable,notice,part = original
    byte_range = _verify_print(bodies,raw_page,notice,part,immutable['notice'])
    evidence = {**immutable,'notice':{**immutable['notice'],'byte_range':byte_range}}
    identity = _identity_for(origin_id,reference,evidence)
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        if _binding(connection,origin_id,reference)!=original:
            raise StaleWork('Notice or issuer route changed during source verification')
        written = connection.execute('''INSERT INTO public.dentro_iaia_handoff_opening_authority
            (qualification_id,origin_id,range_run_id,root_id,publication_day,attempt,input_digest,receipt_digest,
             evidence,reviewer,reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (identity,origin_id,*reference.key(),Jsonb(evidence),reviewer,reason)).rowcount
        saved = _stored(connection,identity)
        if saved!=(origin_id,*reference.key(),evidence,'pending_issuer'):
            raise ValueError('Stored exact issuer source qualification differs')
    return {**_result(identity,saved),'new_qualification':bool(written)}


def _read_current(connection, qualification_id):
    saved = _stored(connection,qualification_id)
    if saved is None:
        raise ValueError('Unknown handoff opening qualification')
    origin,reference,evidence = saved[0],RangeDay(*saved[1:7]),saved[7]
    if _identity_for(origin,reference,evidence)!=qualification_id:
        raise ValueError('Saved handoff opening evidence digest differs')
    expected,reviewed_notice,_ = _binding(connection,origin,reference)
    notice = {key:value for key,value in evidence['notice'].items() if key!='byte_range'}
    if {**evidence,'notice':notice}!=expected:
        raise StaleWork('Saved notice or exact issuer route is no longer current')
    return _result(qualification_id,saved), reviewed_notice


def read(connection, qualification_id):
    """Recheck both current authorities before returning a source-only qualification."""
    boundary(connection)
    _identity(qualification_id)
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        result, _ = _read_current(connection, qualification_id)
        return result
