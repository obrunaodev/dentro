"""Validate reviewed same-act membership and exact ordered source anchors without fuzzy matching."""
import math
from datetime import date

from rebuild.institutions.source import canonical,digest
from rebuild.publishers.publisher import portuguese_date


def _members(candidate,scope):
    if (type(scope) is not dict or set(scope)!={'boxes','word_orders'} or type(scope['boxes']) is not list
            or not 1<=len(scope['boxes'])<=8 or type(scope['word_orders']) is not list or not 1<=len(scope['word_orders'])<=512
            or any(type(n) is not int for n in scope['word_orders'])):
        raise ValueError('Bounded reviewed act geometry and explicit word membership required')
    for box in scope['boxes']:
        if (type(box) is not list or len(box)!=4 or any(type(n) not in (int,float) or not math.isfinite(n) for n in box)
                or not 0<=box[0]<box[2]<=candidate['width'] or not 0<=box[1]<box[3]<=candidate['height']):
            raise ValueError('Reviewed act box escapes its own original page')
    selected = [word for word in candidate['words'] if any(
        box[0]<=word['bbox'][0]<word['bbox'][2]<=box[2] and box[1]<=word['bbox'][1]<word['bbox'][3]<=box[3]
        for box in scope['boxes'])]
    orders = [word['order'] for word in selected]
    if scope['word_orders']!=orders or len(orders)!=len(set(orders)):
        raise ValueError('Act membership must include exactly fully-contained source words')
    return selected


def _anchor(words,orders):
    if type(orders) is not list or not 1<=len(orders)<=16 or any(type(n) is not int for n in orders):
        raise ValueError('Bounded exact source-anchor word references required')
    positions = {word['order']:index for index,word in enumerate(words)}
    if any(order not in positions for order in orders):
        raise ValueError('Anchor is outside the reviewed act membership')
    start = positions[orders[0]]
    if orders!=[word['order'] for word in words[start:start+len(orders)]]:
        raise ValueError('Anchor must be consecutive inside the reviewed act sequence')
    text = [word['text'] for word in words[start:start+len(orders)]]
    matches = sum([word['text'] for word in words[index:index+len(text)]]==text for index in range(len(words)-len(text)+1))
    if matches!=1:
        raise ValueError('Source anchor is ambiguous inside this act')
    return start,start+len(orders),text


def _publication(scan,copy,review):
    fields={'date','edition','section','printed_page','act_date'}
    publication,evidence=review['publication'],review['publication_evidence']
    if (type(publication) is not dict or set(publication)!=fields or type(evidence) is not dict or set(evidence)!={'scan','copy'}
            or any(not isinstance(publication[key],str) or not 1<=len(publication[key])<=64 for key in fields)
            or not publication['printed_page'].isdigit() or not 1<=int(publication['printed_page'])<=2000):
        raise ValueError('Exact publication fields and independently cited metadata positions required')
    parsed={key:date.fromisoformat(publication[key]) for key in ('date','act_date')}
    if any(parsed[key].isoformat()!=publication[key] for key in parsed):
        raise ValueError('Canonical publication and act dates required separately')
    for side,candidate in (('scan',scan),('copy',copy)):
        if type(evidence[side]) is not dict or set(evidence[side])!=fields:
            raise ValueError('Every publication field requires its own original source references')
        for field in fields:
            orders=evidence[side][field]
            if (type(orders) is not list or not 1<=len(orders)<=16 or any(type(n) is not int or not 0<=n<len(candidate['words']) for n in orders)
                    or orders!=list(range(orders[0],orders[0]+len(orders)))):
                raise ValueError('Bounded consecutive publication metadata references required')
            if field=='act_date' and not set(orders).issubset(review[side+'_scope']['word_orders']):
                raise ValueError('Act-date evidence must belong to this reviewed act, not another page region')
            text=' '.join(candidate['words'][n]['text'] for n in orders).strip(' ,.;')
            # Metadata dates have distinct printed formats. This normalization
            # never changes literal support or OCR character evidence.
            options=([publication[field],parsed[field].strftime('%d/%m/%Y'),portuguese_date(parsed[field])]
                     if field in parsed else [publication[field]])
            if text.casefold() not in [option.casefold() for option in options]:
                raise ValueError('Reviewed publication field differs from its cited source words')


def derive(scan,copy,review):
    """Derive only exact uniquely bracketed token pairs from a trusted reviewed act qualification."""
    if (type(review) is not dict or set(review)!={'version','reviewer','reason','publication','publication_evidence','scan_scope','copy_scope','anchors'}
            or type(review['version']) is not int or review['version']!=1 or not isinstance(review['reviewer'],str) or not 1<=len(review['reviewer'])<=120
            or not isinstance(review['reason'],str) or not 1<=len(review['reason'])<=500
            or type(review['anchors']) is not list or not 4<=len(review['anchors'])<=16 or len(canonical(review))>32768):
        raise ValueError('Explicit bounded internal reviewed same-act evidence required')
    for candidate in (scan,copy):
        if (type(candidate) is not dict or type(candidate.get('words')) is not list or len(candidate['words'])>100000
                or any(type(candidate.get(key)) not in (int,float) or not math.isfinite(candidate[key]) or candidate[key]<=0 for key in ('width','height'))):
            raise ValueError('Bounded source candidate geometry required')
        for word in candidate['words']:
            if (type(word) is not dict or type(word.get('order')) is not int or not isinstance(word.get('text'),str) or not word['text']
                    or type(word.get('bbox')) is not list or len(word['bbox'])!=4
                    or any(type(n) not in (int,float) or not math.isfinite(n) for n in word['bbox'])):
                raise ValueError('Exact original source-word positions required')
    _publication(scan,copy,review)
    left,right = _members(scan,review['scan_scope']),_members(copy,review['copy_scope'])
    anchors = []
    roles = []
    for anchor in review['anchors']:
        if type(anchor) is not dict or set(anchor)!={'role','scan_words','copy_words'} or anchor['role'] not in ('start','body','identity','stop'):
            raise ValueError('Reviewed start/body/identity/stop anchor required')
        a,b = _anchor(left,anchor['scan_words']),_anchor(right,anchor['copy_words'])
        if a[2]!=b[2] or anchors and (a[0]<anchors[-1][0][1] or b[0]<anchors[-1][1][1]):
            raise ValueError('Anchors differ or do not have the same unambiguous source order')
        anchors.append((a,b))
        roles.append(anchor['role'])
    if roles[0]!='start' or roles[-1]!='stop' or 'body' not in roles or 'identity' not in roles:
        raise ValueError('Qualification requires start, body, identity and stop anchors')
    if anchors[-1][0][1]!=len(left) or anchors[-1][1][1]!=len(right):
        raise ValueError('Stop anchors must end both explicitly reviewed act memberships')
    pairs = []
    for index,(a,b) in enumerate(anchors):
        pairs.extend([left[x]['order'],right[y]['order']] for x,y in zip(range(a[0],a[1]),range(b[0],b[1])))
        if index+1<len(anchors):
            following = anchors[index+1]
            if following[0][0]-a[1]==following[1][0]-b[1]:
                pairs.extend([left[x]['order'],right[y]['order']] for x,y in zip(range(a[1],following[0][0]),range(b[1],following[1][0])))
    return {'format_version':1,'review':review,'pairs':pairs,
            'scan_words':[word['order'] for word in left],'copy_words':[word['order'] for word in right],
            'mapping_kind':'reviewed_act_scope_exact_brackets','qualification_input_sha256':digest(canonical(review)),
            'automatic_act_association':False,'page_approval':False,'fact_approval':False}
