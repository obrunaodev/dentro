"""Combine bounded current proof ranges without latest-wins or stored character rows."""

MAX_PROOFS = 64


def combine(words,proofs,*,exhausted=False,excluded_word_orders=None):
    """Make contradictions disputed and missing/over-budget evidence pending for this exact word span."""
    if type(words) is not list or type(proofs) is not list or len(proofs)>MAX_PROOFS or type(exhausted) is not bool:
        raise ValueError('Bounded current word/proof scope required')
    if any(type(word) is not dict or type(word.get('order')) is not int or not isinstance(word.get('text'),str)
           or not word['text'] for word in words):
        raise ValueError('Exact OCR word/character references required')
    lengths = {word['order']:len(word['text']) for word in words}
    excluded=[] if excluded_word_orders is None else excluded_word_orders
    if type(excluded) is not list or len(excluded)>4096 or any(type(n) is not int or not 0<=n<100000 for n in excluded):
        raise ValueError('Bounded withheld native-overlap references required')
    if len(lengths)!=len(words) or not 1<=len(words)<=64 or sum(lengths.values())>4096:
        raise ValueError('Bounded unique OCR character scope required')
    flags = {word:[[False,False] for _ in range(length)] for word,length in lengths.items()}
    if not exhausted:
        for proof in proofs:
            if type(proof) is not dict or any(type(proof.get(field)) is not list for field in ('supported','disputed','pending')):
                raise ValueError('Bounded retained proof ranges required')
            for field,index in (('supported',0),('disputed',1)):
                for span in proof[field]:
                    word,start,end = span['word'],span['start'],span['end']
                    if word not in lengths:
                        continue
                    if type(start) is not int or type(end) is not int or not 0<=start<end<=lengths[word]:
                        raise ValueError('Stored proof escapes immutable OCR character scope')
                    for character in range(start,end):
                        flags[word][character][index]=True
    result = {'supported':[],'disputed':[],'pending':[],'scope':'current_character_union',
              'proof_count':len(proofs),'budget_exhausted':exhausted,'page_approval':False,'fact_approval':False}
    result['withheld_native_overlap_words']=[word for word in lengths if word in excluded]
    for word,states in flags.items():
        selected = ['pending' if word in excluded else 'disputed' if disputed else 'supported' if supported else 'pending' for supported,disputed in states]
        start = 0
        for index in range(1,len(selected)+1):
            if index<len(selected) and selected[index]==selected[start]:
                continue
            result[selected[start]].append({'word':word,'start':start,'end':index})
            start=index
    result['span_fully_supported']=bool(result['supported']) and not result['disputed'] and not result['pending']
    result['state']='unknown_budget' if exhausted else 'supported' if result['span_fully_supported'] else 'disputed' if result['disputed'] else 'partial' if result['supported'] else 'pending'
    return result
