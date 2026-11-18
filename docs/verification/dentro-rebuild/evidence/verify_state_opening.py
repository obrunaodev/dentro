"""Recheck one retained state opening and its current D3 attachment on an isolated candidate."""

import argparse
from datetime import date
from itertools import groupby
import json
from pathlib import Path
import re
import subprocess

from rebuild.blind.handoff import discover, notice_urls
from rebuild.blind.handoff_capture import retained_fetcher
from rebuild.blind.handoff_trust import scope_for
from rebuild.catalog.act_evidence import read_native_window
from rebuild.catalog.act_identity_policy import _printed_line
from rebuild.catalog.act_scope import read_scope, register_scope
from rebuild.catalog.contest_identity_store import read_contest_identity
from rebuild.catalog.reviewed_allocation_store import read as read_allocation
from rebuild.institutions.source import digest
from rebuild.listings.range_gazettes import pdf_from_edition
from rebuild.listings.range_handoff import _body, _checkpoint, _verified_pages, MAX_CHECKPOINT_LINE, MAX_RESPONSE
from rebuild.listings.routes import current
from rebuild.listings.runner import connect
from rebuild.publishers.publisher import portuguese_date


_NUMBER = r'N[º°.] ([0-9]{1,9}/[0-9]{4})'
_EXTRACT = re.compile(rf'^EXTRATO D[OE] EDITAL {_NUMBER},?\s+CONCURSO\s+PÚBLICO\b',re.I)
_ISSUE = re.compile(rf'EDITAL D[OE] CONCURSO PÚBLICO {_NUMBER}, (.+)',re.I)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def exact_span(raw, notice):
    locator = notice['locator']
    text = raw.decode('utf-8')
    start,end = locator['text_start'],locator['text_end']
    require(digest(raw)==locator['page_raw_text_sha256'] and 0<=start<end<=len(text)
            and text[start:end]==notice['text'],'The notice differs from its exact retained page span')
    number = _EXTRACT.match(notice['text'])
    require(number is not None,'The reviewed span is outside the original opening extract')
    issuer = re.search(r'\n(A[^,]+), no uso de suas atribuições legais,',notice['text'])
    require(issuer is not None,'The opening extract lacks a named issuer declaration')
    return number[1],issuer[1]


def retained_notice(directory, raw_page, notice):
    locator = notice['locator']
    bodies = (directory/'bodies').resolve()
    with (directory/'checkpoints.jsonl').open('rb') as stream:
        entries = []
        while raw := stream.readline(MAX_CHECKPOINT_LINE+1):
            require(len(raw)<=MAX_CHECKPOINT_LINE,'Date range checkpoint exceeds its evidence budget')
            entry,_ = _checkpoint(raw)
            if entry['receipt_digest']==locator['checkpoint_sha256']:
                entries.append(entry['result'])
    require(len(entries)==1,'The exact notice day checkpoint is unavailable or ambiguous')
    payload, = entries
    require(payload['day']==locator['date'] and payload['state']=='checked','The notice day was not checked')
    edition, = [value for value in payload['editions'] if value['id']==locator['edition_id']]
    part, = [value for value in edition.get('pdf_parts',[edition]) if value['pdf_url']==notice['url']]
    attachment, = [value for value in payload['attachments']
                   if (value['url'],value['pdf_sha256'])==(notice['url'],notice['sha256'])]
    receipts = {(r['url'],r['sha256']) for r in payload['requests'] if r['status']==200 and r['method']=='GET'}
    pages = _verified_pages(bodies,attachment,part,receipts)
    page = locator['page']-part.get('pdf_page_offset',0)
    require(1<=page<=len(pages) and part['date']==locator['date'],'The exact edition physical page differs')
    pdf = pdf_from_edition(_body(bodies,attachment['source_sha256'],MAX_RESPONSE),part)
    rerendered = subprocess.run(['pdftotext','-f',str(page),'-l',str(page),'-raw','-','-'],
                               input=pdf,capture_output=True,check=True,timeout=30).stdout
    require(0<raw_page.stat().st_size<=1024*1024,'Reviewed page text exceeds its evidence budget')
    page_text = raw_page.read_bytes()
    identity = exact_span(page_text,notice)
    # Poppler versions differ in whitespace at some character and page boundaries.
    span = ''.join(notice['text'].split())
    require(''.join(rerendered.decode('utf-8').split()).count(span)==1,
            'The re-extracted original page does not contain one exact notice character sequence')
    return identity,page_text,digest(rerendered)


def retained_attachment(connection, capture, inputs, lineage):
    context = inputs['handoff']
    notice,policy = context['notice'],context['policy']
    roots = list(dict.fromkeys(item['url'] for item in notice_urls(notice['text']) if item['error'] is None))
    require(roots==inputs['pages'],'Handoff roots differ from the printed notice')
    report,_ = discover(notice,policy,tuple(context['window']),fetcher=retained_fetcher(capture))
    receipt = lineage['current_receipt']
    matches = [item for item in report['documents'] if item['publication_id']==lineage['publication_id']
               and item['download_status']=='acquired' and item['publication_date']==notice['locator']['date']
               and any((a['url'],a['sha256'])==(receipt['source_url'],receipt['document_digest']) for a in item['attachments'])]
    require(len(matches)==1,'The acquired issuer attachment differs from the verified graph')
    url,path = receipt['source_url'],[]
    for _ in range(4):
        rows = connection.execute('''SELECT page_number,body_digest,discovery_evidence->'task'
            FROM public.dentro_iaia_listing_page WHERE scan_id=%s AND source_url=%s
              AND jsonb_typeof(discovery_evidence->'receipt')='object' ''',(receipt['scan_id'],url)).fetchall()
        require(len(rows)==1,'The actual retained C task is ambiguous or unavailable')
        page_number,checksum,task = rows[0]
        parent = task['parent']
        require(task['issuer_bound'] and checksum==report['receipts'][url]['sha256']
                and any(edge['url']==url and edge['parent_url']==parent for edge in report['edges']),
                'The actual retained C task no longer replays its issuer-bound source edge')
        path.append({'url':url,'parent':parent,'scan_page':page_number,'body_digest':checksum})
        if url in roots:
            break
        url = parent
    require(path[0]['scan_page']==receipt['receipt_page'] and path[0]['body_digest']==receipt['document_digest']
            and path[-1]['url'] in roots and path[-1]['parent']==notice['url']
            and scope_for(policy,path[-1]['url'])['kind']=='institution','The C path differs from the original issuer attachment')
    return list(reversed(path))


def opening_fragment(page, number, issuer, published):
    require(page['state']=='native_evidence' and page['page']==1,'Issuer opening needs accepted original page 1')
    lines = []
    for _,group in groupby(page['words'],lambda word:round(word['bbox'][1])):
        row = list(group)
        text = ' '.join(word['text'] for word in row)
        if re.fullmatch(r'1\.? DAS DISPOSIÇÕES PRELIMINARES',text,re.I):
            break
        require(not lines or row[0]['bbox'][1]>lines[-1][0]['bbox'][1],'Opening block has ambiguous row order')
        require(_printed_line([(1,word) for word in row]),'Opening block has a detached physical line')
        lines.append(row)
    else:
        raise ValueError('Opening block does not reach the first numbered section')
    content = [' '.join(word['text'] for word in line) for line in lines]
    heading = _ISSUE.fullmatch(content[0]) if len(content)>2 else None
    identity = (number,portuguese_date(date.fromisoformat(published)))
    require(heading is not None and heading.groups()==identity,'Issuer opening number or printed date differs')
    declaration = ' '.join(content[1:])
    named = re.match(r'(A [^,]+), em conformidade com os preceitos constitucionais',declaration)
    normalize = lambda value: ''.join(char for char in value.casefold() if char.isalnum())
    require(named is not None and normalize(named[1])==normalize(issuer),'Issuer name differs from the opening extract')
    require(re.search(r'\bestabelece as normas para a realização de Concurso Público destinado à admissão de candidatos '
                      r'para o preenchimento de vagas do Quadro de Empregos Públicos\b',declaration,re.I)
            and declaration.endswith('neste edital e em seus Anexos.'),'The printed clause does not complete the operative opening')
    require(lines[0][0]['order']==0,'The opening heading is outside the first physical row')
    fragment = {key:page[key] for key in ('page','candidate_id','decision_id','decision_digest')}
    return {**fragment,'part':0,'start':0,'stop':lines[-1][-1]['order']+1},content[0],named[1]


def exact_native_pair(view, evidence):
    lineage = evidence['lineage']
    source = view['source']
    require((source['document_digest'],source['run_id'])==(evidence['document_sha256'],evidence['run_id'])
            and all(source[key]==lineage[key] for key in ('source_key','origin_id','receipt_binding'))
            and view['provenance']['current_receipt']==lineage['current_receipt']
            and view['native_policy_revision']==lineage['native_policy_revision'],
            'Opening and workplace do not share the exact current issuer receipt')
    page = view['pages'][evidence['original_page']-1]
    require(page['state']=='native_evidence' and (page['candidate_id'],page['decision_id'])
            ==(lineage['native_candidate_id'],lineage['native_decision_id']),'Workplace no longer selects its native page')


def reject(call, *args):
    try:
        call(*args)
    except ValueError:
        return
    raise ValueError('A negative control was incorrectly accepted')


def verify(connection, directory, raw_page, capture, allocation_id, reviewer):
    evidence = read_allocation(connection,allocation_id)['evidence']
    lineage = evidence['lineage']
    generation,_,inputs = current(connection,lineage['source_key'],lineage['listing_key'])
    scanned, = connection.execute('SELECT inputs FROM public.dentro_iaia_listing_scan WHERE scan_id=%s',
                                  (lineage['current_receipt']['scan_id'],)).fetchone()
    require(generation==lineage['current_receipt']['generation'] and inputs==scanned
            and inputs['adapter']=='handoff-v1','The current C scan differs from the role evidence')
    notice = inputs['handoff']['notice']
    (number,issuer),page_text,rerendered_digest = retained_notice(directory,raw_page,notice)
    path = retained_attachment(connection,capture,inputs,lineage)
    snapshot = read_native_window(connection,evidence['run_id'],lineage['origin_id'],limit=evidence['original_page'])
    exact_native_pair(snapshot,evidence)
    page,published = snapshot['pages'][0],notice['locator']['date']
    fragment,heading,issuer_name = opening_fragment(page,number,issuer,published)
    reject(exact_span,page_text,{**notice,'text':notice['text']+' replacement'})
    reject(opening_fragment,page,number,issuer,'2000-01-01')
    reject(opening_fragment,{**page,'words':page['words'][:fragment['stop']-1]},number,issuer,published)
    reject(exact_native_pair,{**snapshot,'source':{**snapshot['source'],'document_digest':'0'*64}},evidence)
    review = {'version':1,'receipt_binding':lineage['receipt_binding'],'fragments':[fragment]}
    scope = register_scope(connection,evidence['run_id'],lineage['origin_id'],review,reviewer,
                           'Original issuer page heading and complete opening paragraph, verified against the printed diary extract')
    reread = read_scope(connection,scope['proof_id'])
    require(scope['status']==reread['status']=='verified' and reread['proof']['source']==snapshot['source'],
            'The exact opening scope could not be replayed')
    require(read_allocation(connection,allocation_id)['evidence']==evidence,'The selected role changed during verification')
    identity = read_contest_identity(connection,scope['proof_id'])
    require(identity['reason']=='unsupported_source_authority','The handoff review changed E1 authority')
    return {'notice':notice['locator'],'notice_rerendered_sha256':rerendered_digest,
            'issuer_path':path,'issuer':issuer_name,'heading':heading,
            'source':snapshot['source'],'current_receipt':lineage['current_receipt'],'scope_id':scope['scope_id'],
            'proof_id':scope['proof_id'],'fragment':fragment,'new_proof':scope['new_proof'],
            'allocation_id':allocation_id,'allocation_qualification_id':lineage['qualification_id'],
            'allocation_cells':evidence['cells'],'workplace':evidence['workplace'],'role':evidence['title'],
            'role_page':evidence['original_page'],'role_row':evidence['same_row']['row'],
            'negative_controls':4,'identity':identity,'fact_approval':False}


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('diary_capture',type=Path)
    parser.add_argument('reviewed_raw_page',type=Path)
    parser.add_argument('handoff_capture',type=Path)
    parser.add_argument('allocation_id')
    parser.add_argument('reviewer')
    args = parser.parse_args()
    with connect() as database:
        print(json.dumps(verify(database,args.diary_capture,args.reviewed_raw_page,args.handoff_capture,
                                args.allocation_id,args.reviewer),ensure_ascii=False))
