"""Compare independently transcribed target characters without correcting OCR evidence."""
import re

RULE_VERSION = 1


def _pending(words,reason):
    return [{'word':word['order'],'start':0,'end':len(word['text']),'reason':reason} for word in words]


def _runs(word,token,offset):
    supported,disputed = [],[]
    start = 0
    equal = word['text'][0]==token[0]
    for index in range(1,len(token)+1):
        if index<len(token) and (word['text'][index]==token[index])==equal:
            continue
        span = {'word':word['order'],'start':start,'end':index,
                'verifier_start':offset+start,'verifier_end':offset+index}
        (supported if equal else disputed).append(span)
        if index<len(token):
            start,equal = index,word['text'][index]==token[index]
    return supported,disputed


def align(words,transcript,state):
    """Support only exact aligned character ranges; retain every disagreement or ambiguity."""
    if (type(words) is not list or not 1<=len(words)<=64
            or state not in ('transcribed','unresolved','unavailable')
            or transcript is not None and (not isinstance(transcript,str) or len(transcript.encode())>4096)):
        raise ValueError('Bounded OCR target and independent transcript required')
    for index,word in enumerate(words):
        if (type(word) is not dict or type(word.get('order')) is not int or not 0<=word['order']<100000
                or not isinstance(word.get('text'),str) or not 0<len(word['text'])<=4096
                or index and word['order']!=words[index-1]['order']+1):
            raise ValueError('Exact contiguous OCR word references required')
    if sum(len(word['text']) for word in words)>4096:
        raise ValueError('OCR target character bound exceeded')
    result = {'rule_version':RULE_VERSION,'scope':'literal_character_spans_only','page_approval':False,
              'fact_approval':False,'span_fully_supported':False,'supported':[],'disputed':[],'pending':[]}
    if state!='transcribed' or not transcript:
        result['pending']=_pending(words,'independent_'+state if state!='transcribed' else 'independent_text_empty')
    else:
        tokens = list(re.finditer(r'\S+',transcript))
        if len(tokens)!=len(words) or any(re.search(r'\s',word['text']) for word in words):
            result['pending']=_pending(words,'token_alignment_ambiguous')
        else:
            for word,token in zip(words,tokens):
                if len(word['text'])!=len(token[0]):
                    result['pending'].extend(_pending([word],'character_alignment_ambiguous'))
                    continue
                supported,disputed = _runs(word,token[0],token.start())
                result['supported'].extend(supported)
                result['disputed'].extend(disputed)
    result['span_fully_supported']=bool(result['supported']) and not result['disputed'] and not result['pending']
    result['state']=('supported' if result['span_fully_supported'] else 'partially_supported' if result['supported']
                     else 'disputed' if result['disputed'] else 'pending')
    return result
