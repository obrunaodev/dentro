"""Qualify reviewed official counterparts and retain native literal evidence without rewriting OCR."""
from psycopg.types.json import Jsonb

from rebuild.extraction.queue import _identity,_context,_authorize,_policy as native_policy,StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.repair.scan import _page
from rebuild.repair.verification_store import _selection,_observations
from rebuild.repair.verification_policy import align
from rebuild.repair.native_copy_scope import derive


def _pair(connection,scan_run,scan_page,ocr_id,copy_run,copy_page):
    native_policy(connection)
    contexts = [_context(connection,scan_run),_context(connection,copy_run)]
    for context in sorted(contexts,key=lambda value:(value['source_key'],value['listing_key'],value['publication_id'])):
        _authorize(connection,context)
    scan = _selection(connection,scan_run,scan_page,ocr_id)
    context,native_id,mode,dimensions = _page(connection,copy_run,copy_page)
    if scan['mode']!='scan_eligible' or mode!='native_bypass':
        raise ValueError('Current OCR scan and accepted native counterpart checkpoints required')
    if context['content_digest']==scan['context']['content_digest']:
        raise ValueError('Counterpart must be a distinct independently acquired native document')
    inputs=connection.execute('SELECT active_inputs FROM public.dentro_iaia_listing_route WHERE source_key=%s AND listing_key=%s',
        (context['source_key'],context['listing_key'])).fetchone()[0]
    if inputs['adapter']!='qualified-direct-pdf-v1':
        raise ValueError('Official native counterpart requires current qualified direct C2 acquisition')
    reader=inputs['direct']['policy']['reader']
    return {'scan':scan,'copy_context':context,'copy_native_id':native_id,'copy_dimensions':dimensions,'copy_publication':reader}


def _publication_context(expected,review):
    reader=expected['copy_publication']
    if reader is None:
        return
    publication=review['publication']
    actual={'date':reader['publication_date'],'section':reader['section'],'printed_page':str(reader['page']),'act_date':reader['act_date']}
    if any(publication[key]!=value for key,value in actual.items()) or 'edition' in reader and publication['edition']!=str(reader['edition']):
        raise ValueError('Native act qualification differs from current exact C2 publication metadata')


def _scoped_identity(reader,candidate,review):
    if reader is None:
        return None
    words=[candidate['words'][order] for order in review['copy_scope']['word_orders']]
    tokens=[word['text'].strip(' ,.;:').casefold() for word in words]
    evidence={}
    for field in ('act_identifier','issuing_authority'):
        expected=[token.strip(' ,.;:').casefold() for token in reader[field].split()]
        matches=[index for index in range(len(tokens)-len(expected)+1) if tokens[index:index+len(expected)]==expected]
        if not matches or field=='act_identifier' and len(matches)!=1:
            raise ValueError('Current C2 act/issuer identity is absent or ambiguous inside the reviewed native act')
        refs=[word['order'] for word in words[matches[0]:matches[0]+len(expected)]]
        if field=='act_identifier':
            anchored={order for anchor in review['anchors'] if anchor['role'] in ('start','identity') for order in anchor['copy_words']}
            if not set(refs).issubset(anchored):
                raise ValueError('Current C2 act identifier must be represented by scoped title/identity anchors')
        evidence[field]=reader[field]
        evidence[field+'_words']=refs
    _issuer_prefix(review,evidence)
    return evidence


def _issuer_prefix(review,identity):
    orders=review['copy_scope']['word_orders']
    start=review['anchors'][0]['copy_words'][0]
    prefix=orders[:orders.index(start)]
    if prefix and prefix!=identity['issuing_authority_words']:
        raise ValueError('Unrelated prefix words cannot precede the qualified act title')


def _native(connection,identity):
    row = connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(identity,)).fetchone()
    if row is None or digest(canonical(row[0]))!=identity:
        raise ValueError('Retained official native candidate digest differs')
    return row[0]


def _qualification_identity(value):
    proof = value['proof']
    reviewed = {key:item for key,item in proof['review'].items() if key not in ('reviewer','reason')}
    binding = {key:item for key,item in value.items() if key!='proof'}
    binding['proof']={key:item for key,item in proof.items() if key not in ('review','qualification_input_sha256')}
    binding['review']=reviewed
    return digest(canonical(binding))


def qualify(connection,scan_run,scan_page,ocr_id,copy_run,copy_page,review):
    """Record an internally reviewed same-act scope after deriving unique actual-source anchors."""
    boundary(connection)
    for value in (scan_run,ocr_id,copy_run):
        _identity(value)
    if any(type(page) is not int or not 1<=page<=2000 for page in (scan_page,copy_page)):
        raise ValueError('Original one-based source pages required')
    with connection.transaction():
        expected = _pair(connection,scan_run,scan_page,ocr_id,copy_run,copy_page)
    scan,copy = _observations(connection,ocr_id),_native(connection,expected['copy_native_id'])
    proof = derive(scan,copy,review)
    _publication_context(expected,review)
    proof['counterpart_identity']=_scoped_identity(expected['copy_publication'],copy,review)
    value = {'scan_run':scan_run,'scan_page':scan_page,'ocr_id':ocr_id,'copy_run':copy_run,'copy_page':copy_page,
             'scan_native_id':expected['scan']['native_id'],'copy_native_id':expected['copy_native_id'],
             'scan_digest':scan['document_sha256'],'copy_digest':copy['document_sha256'],'proof':proof}
    identity = _qualification_identity(value)
    encoded = canonical(value).decode('utf-8')
    if len(encoded.encode())>65536:
        raise ValueError('Bounded reviewed qualification required')
    with connection.transaction():
        if _pair(connection,scan_run,scan_page,ocr_id,copy_run,copy_page)!=expected:
            raise StaleWork('Either source/native policy changed during qualification')
        inserted = connection.execute('''INSERT INTO public.dentro_iaia_native_copy_qualification
            (qualification_id,scan_run_id,scan_ocr_id,copy_run_id,copy_native_id,scan_page,copy_page,payload)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''',
            (identity,scan_run,ocr_id,copy_run,expected['copy_native_id'],scan_page,copy_page,encoded)).rowcount
        row = connection.execute('SELECT payload,revoked_at FROM public.dentro_iaia_native_copy_qualification WHERE qualification_id=%s FOR UPDATE',(identity,)).fetchone()
        if row[1] is not None:
            raise StaleWork('This reviewed qualification was revoked and cannot reactivate')
        if row[0]!=value:
            raise ValueError('Immutable reviewed qualification conflicts')
    return {'qualification_id':identity,'new_qualification':inserted,'automatic_act_association':False,
            'mapped_words':len(proof['pairs']),'preferred_native_words':len(proof['copy_words'])}


def _active(connection,qualification_id):
    _identity(qualification_id)
    native_policy(connection)
    row = connection.execute('SELECT payload,revoked_at FROM public.dentro_iaia_native_copy_qualification WHERE qualification_id=%s FOR UPDATE',(qualification_id,)).fetchone()
    if row is None or row[1] is not None:
        raise StaleWork('Native counterpart qualification is missing or revoked')
    value = row[0]
    if _qualification_identity(value)!=qualification_id:
        raise ValueError('Immutable native qualification identity differs')
    expected = _pair(connection,value['scan_run'],value['scan_page'],value['ocr_id'],value['copy_run'],value['copy_page'])
    _publication_context(expected,value['proof']['review'])
    reader=expected['copy_publication']
    identity=value['proof']['counterpart_identity']
    if reader is not None and (identity is None or any(identity[field]!=reader[field] for field in ('act_identifier','issuing_authority'))):
        raise StaleWork('Qualified scoped act identity differs from current C2 source metadata')
    _issuer_prefix(value['proof']['review'],identity)
    if expected['scan']['native_id']!=value['scan_native_id'] or expected['copy_native_id']!=value['copy_native_id']:
        raise StaleWork('Qualified source-native selection changed')
    return value,expected


def revoke_qualification(connection,qualification_id,reason):
    """Withdraw a mistaken reviewed pairing once while retaining its original evidence unchanged."""
    boundary(connection)
    _identity(qualification_id)
    if not isinstance(reason,str) or not 1<=len(reason)<=500:
        raise ValueError('Explicit qualification withdrawal reason required')
    with connection.transaction():
        native_policy(connection)
        changed = connection.execute('''UPDATE public.dentro_iaia_native_copy_qualification
            SET revoked_at=clock_timestamp(),revocation_reason=%s WHERE qualification_id=%s AND revoked_at IS NULL''',(reason,qualification_id)).rowcount
    return {'qualification_id':qualification_id,'revoked':bool(changed)}


def _windows(proof,scan,after_word,limit):
    words = [word for word in proof['scan_words'] if word>=after_word]
    result,cursor = [],0
    while cursor<len(words) and len(result)<limit:
        chosen=[words[cursor]]
        characters=len(scan['words'][chosen[0]]['text'])
        cursor+=1
        if characters>512:
            result.append({'words':chosen,'state':'held_character_bound'})
            continue
        while cursor<len(words) and len(chosen)<8 and words[cursor]==chosen[-1]+1:
            following=len(scan['words'][words[cursor]]['text'])
            if characters+following>512:
                break
            chosen.append(words[cursor])
            characters+=following
            cursor+=1
        result.append({'words':chosen,'state':'planned'})
    return result,words[cursor] if cursor<len(words) else None


def _prepared(value,expected,scan,copy,chosen):
    mapping = dict(value['proof']['pairs'])
    counterparts = [mapping[word] for word in chosen if word in mapping]
    source_words = [scan['words'][word] for word in chosen]
    if len(counterparts)==len(chosen):
        transcript = ' '.join(copy['words'][word]['text'] for word in counterparts)
        decision = align(source_words,transcript,'transcribed') if len(transcript.encode())<=4096 else align(source_words,None,'unresolved')
    else:
        decision = align(source_words,None,'unresolved')
    decision['proof_kind']='official_native_counterpart'
    decision['preferred_native_word_orders']=counterparts
    decision['counterpart_native_id']=value['copy_native_id']
    decision['counterpart_digest']=value['copy_digest']
    decision['counterpart_page']=value['copy_page']
    values = (expected['scan']['native_id'],value['ocr_id'],chosen[0],chosen[-1]+1,
              expected['scan']['context']['policy_revision'],expected['scan']['policy'])
    return values,decision,canonical(decision).decode('utf-8')


def apply_copy(connection,qualification_id,*,after_word=0,max_regions=4):
    """Publish a finite window of scoped native-copy literal links from an existing reviewed grant."""
    boundary(connection)
    if type(after_word) is not int or not 0<=after_word<=100000 or type(max_regions) is not int or not 1<=max_regions<=16:
        raise ValueError('Bounded native-copy work cursor required')
    with connection.transaction():
        value,expected = _active(connection,qualification_id)
    scan,copy = _observations(connection,value['ocr_id']),_native(connection,value['copy_native_id'])
    windows,next_word = _windows(value['proof'],scan,after_word,max_regions)
    results=[]
    for window in windows:
        chosen=window['words']
        if window['state']!='planned':
            results.append({'status':window['state'],'start_word':chosen[0],'end_word':chosen[-1]+1,
                            'new_decision':0,'support_requires_current_union':True})
            continue
        values,decision,encoded=_prepared(value,expected,scan,copy,chosen)
        identity = digest(canonical([qualification_id,*values]))
        with connection.transaction():
            current,selected = _active(connection,qualification_id)
            if current!=value or selected!=expected:
                raise StaleWork('Counterpart/source/qualification authority changed during work')
            inserted = connection.execute('''INSERT INTO public.dentro_iaia_native_copy_span_decision
                (decision_id,qualification_id,native_candidate_id,ocr_candidate_id,start_word,end_word,
                 native_policy_revision,verification_policy_revision,decision)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''',(identity,qualification_id,*values,encoded)).rowcount
            row = connection.execute('SELECT decision FROM public.dentro_iaia_native_copy_span_decision WHERE decision_id=%s',(identity,)).fetchone()
            if row!=(decision,):
                raise ValueError('Immutable native-copy character proof conflicts')
        results.append({'decision_id':identity,'start_word':values[2],'end_word':values[3],'new_decision':inserted,
                        'candidate_alignment_state':decision['state'],'support_requires_current_union':True})
    return {'qualification_id':qualification_id,'regions':results,'next_word':next_word,
            'scan_run':value['scan_run'],'scan_page':value['scan_page'],'ocr_candidate_id':value['ocr_id'],
            'preferred_literal_source':'official_native_counterpart','page_approval':False,'fact_approval':False}


def preferred(connection,qualification_id,*,after_member=0,limit=32):
    """Read bounded current official native act words with their own positions, without repairing OCR."""
    boundary(connection)
    if type(after_member) is not int or not 0<=after_member<=512 or type(limit) is not int or not 1<=limit<=64:
        raise ValueError('Bounded native act-member cursor required')
    with connection.transaction():
        value,expected = _active(connection,qualification_id)
        orders=value['proof']['copy_words'][after_member:after_member+limit]
        rows=connection.execute('''SELECT word FROM public.dentro_iaia_native_candidate c,
            jsonb_array_elements(c.candidate->'words') WITH ORDINALITY t(word,ord)
            WHERE c.candidate_id=%s AND ord-1=ANY(%s::int[]) ORDER BY ord LIMIT 64''',(value['copy_native_id'],orders)).fetchall()
        context=expected['copy_context']
        origins=connection.execute('''SELECT source_url,final_url FROM public.dentro_iaia_public_document_origin
            WHERE source_key=%s AND listing_key=%s AND publication_id=%s AND item_digest=%s AND content_digest=%s
            ORDER BY source_url LIMIT 10''',(context['source_key'],context['listing_key'],context['publication_id'],context['item_digest'],value['copy_digest'])).fetchall()
    return {'proof_kind':'official_native_counterpart','qualification_id':qualification_id,
            'document_sha256':value['copy_digest'],'native_candidate_id':value['copy_native_id'],'page':value['copy_page'],
            'words':[row[0] for row in rows],'origins':[{'source_url':row[0],'final_url':row[1]} for row in origins],
            'next_member':after_member+len(rows) if after_member+len(rows)<len(value['proof']['copy_words']) else None,
            'read_time_evidence':True,'write_capability':False,'page_approval':False,'fact_approval':False}
