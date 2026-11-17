"""Derive finite same-line pixel targets from immutable OCR word geometry."""
import math

PLANNER_VERSION = 2
MAX_WORDS = 8
MAX_CHARACTERS = 512


def _box(word,width,height):
    box = word.get('bbox')
    if (type(box) is not list or len(box)!=4
            or any(type(n) not in (int,float) or not math.isfinite(n) for n in box)
            or not 0<=box[0]<box[2]<=width or not 0<=box[1]<box[3]<=height):
        return None
    return box


def _padded(box,width,height,padding):
    return [round(max(0,box[0]-padding),6),round(max(0,box[1]-padding),6),
            round(min(width,box[2]+padding),6),round(min(height,box[3]+padding),6)]


def _region(words,cursor,width,height,source_orders,excluded):
    first,word = cursor,words[cursor]
    if type(word) is not dict or word.get('order')!=cursor or not isinstance(word.get('text'),str) or not word['text']:
        raise ValueError('Ordered OCR words required')
    box = _box(word,width,height)
    if cursor in excluded:
        return {'start_word':cursor,'end_word':cursor+1,'state':'held_native_overlap'},cursor+1
    if box is None or len(word['text'])>MAX_CHARACTERS:
        return {'start_word':cursor,'end_word':cursor+1,'state':'held_geometry' if box is None else 'held_character_bound'},cursor+1
    box = list(box)
    band,last_x,characters = box[1:4:2],box[2],len(word['text'])
    cursor+=1
    while cursor<len(words) and cursor-first<MAX_WORDS:
        if cursor in excluded or source_orders[cursor]!=source_orders[cursor-1]+1:
            break
        following = words[cursor]
        if type(following) is not dict or following.get('order')!=cursor or not isinstance(following.get('text'),str) or not following['text']:
            raise ValueError('Ordered OCR words required')
        adjacent = _box(following,width,height)
        if adjacent is None:
            break
        top,bottom = max(band[0],adjacent[1]),min(band[1],adjacent[3])
        if top>=bottom or not last_x<=adjacent[0]<=last_x+36 or characters+len(following['text'])>MAX_CHARACTERS:
            break
        band,last_x,characters = [top,bottom],adjacent[2],characters+len(following['text'])
        box = [min(box[0],adjacent[0]),min(box[1],adjacent[1]),max(box[2],adjacent[2]),max(box[3],adjacent[3])]
        cursor+=1
    return {'start_word':first,'end_word':cursor,'state':'planned','target':_padded(box,width,height,2),
            'context':_padded(box,width,height,12)},cursor


def regions(candidate,*,after_word=0,limit=4):
    """Plan at most sixteen regions and return a finite word cursor; never invoke a verifier."""
    if (type(candidate) is not dict or type(candidate.get('words')) is not list or len(candidate['words'])>100000
            or type(after_word) is not int or not 0<=after_word<=len(candidate['words'])
            or type(limit) is not int or not 1<=limit<=16):
        raise ValueError('Bounded OCR page and region cursor required')
    width,height = candidate.get('width'),candidate.get('height')
    if any(type(n) not in (int,float) or not math.isfinite(n) or not 0<n<=1000000 for n in (width,height)):
        raise ValueError('Finite page dimensions required')
    words,planned,cursor = candidate['words'],[],after_word
    source_orders=candidate.get('word_source_orders',list(range(len(words))))
    excluded=candidate.get('excluded_word_orders',[])
    if (type(source_orders) is not list or len(source_orders)!=len(words)
            or any(type(n) is not int or not 0<=n<100000 for n in source_orders) or source_orders!=sorted(set(source_orders))
            or type(excluded) is not list or any(type(n) is not int or not 0<=n<len(words) for n in excluded)):
        raise ValueError('Bounded exact token-source and held-overlap references required')
    excluded=set(excluded)
    while cursor<len(words) and len(planned)<limit:
        region,cursor = _region(words,cursor,width,height,source_orders,excluded)
        planned.append(region)
    return {'planner_version':PLANNER_VERSION,'regions':planned,'next_word':cursor if cursor<len(words) else None,
            'word_count':len(words),'after_word':after_word,'limit':limit}
