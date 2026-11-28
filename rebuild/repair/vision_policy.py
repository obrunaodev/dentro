"""Describe exact literal gaps without turning ownership uncertainty into a transcription request."""
import math

from rebuild.extraction.queue import _identity
from rebuild.native.pixel_vision import MAX_CROP_PIXELS,MAX_CROP_BYTES,CONFIGURATION
from rebuild.repair.verification_plan import _box,_padded,MAX_WORDS,MAX_CHARACTERS

RULE_VERSION=1
GAPS={
    'ocr_words':{'kind','ocr_candidate_id','mixed_region_id','start_word','end_word'},
    'ocr_region':{'kind','ocr_candidate_id','mixed_region_id','crop'},
    'mixed_failure':{'kind','region_id'},
    'cell':{'kind','qualification_id','table','cell'},
    'header':{'kind','header_id'},
}


def validate_gap(value):
    """Accept source references and physical geometry only, never supplied text or acceptance flags."""
    if type(value) is not dict or not isinstance(value.get('kind'),str) or value['kind'] not in GAPS or set(value)!=GAPS[value['kind']]:
        raise ValueError('Exact typed deterministic-gap references required')
    for key in ('ocr_candidate_id','region_id','qualification_id','header_id'):
        if key in value:
            _identity(value[key])
    if 'mixed_region_id' in value and value['mixed_region_id'] is not None:
        _identity(value['mixed_region_id'])
    if value['kind']=='ocr_words' and (any(type(value[k]) is not int for k in ('start_word','end_word'))
            or not 0<=value['start_word']<value['end_word']<=100000):
        raise ValueError('Exact nonempty OCR word range required')
    if value['kind']=='cell' and (type(value['table']) is not int or not 0<=value['table']<1000
            or type(value['cell']) is not int or not 0<=value['cell']<100000):
        raise ValueError('Bounded original layout cell references required')
    if value['kind']=='ocr_region' and not box(value['crop']):
        raise ValueError('Explicit empty-OCR physical crop required')


def box(value):
    """Validate a positive finite PDF-point rectangle without assuming page ownership."""
    return (type(value) is list and len(value)==4 and all(type(n) in (int,float) and math.isfinite(n) for n in value)
            and 0<=value[0]<value[2] and 0<=value[1]<value[3])


def crop_pair(candidate,words,physical=None):
    """Derive bounded target/context geometry; empty OCR receives no fabricated word references."""
    if type(candidate) is not dict or type(words) is not list or any(type(candidate.get(k)) not in (int,float)
            or not math.isfinite(candidate[k]) or candidate[k]<=0 for k in ('width','height')):
        raise ValueError('Exact original-page geometry required')
    width,height=candidate['width'],candidate['height']
    if words:
        if len(words)>MAX_WORDS or sum(len(w['text']) for w in words)>MAX_CHARACTERS:
            return None,'needs_bounded_word_range'
        boxes=[_box(word,width,height) for word in words]
        if any(value is None for value in boxes):
            return None,'word_geometry_unresolved'
        raw=[min(v[0] for v in boxes),min(v[1] for v in boxes),max(v[2] for v in boxes),max(v[3] for v in boxes)]
        target=_padded(raw,width,height,2)
    else:
        if not box(physical) or physical[2]>width or physical[3]>height:
            return None,'empty_ocr_crop_unresolved'
        raw,target=physical,list(physical)
    context=_padded(raw,width,height,12)
    scale=72/CONFIGURATION['dpi']
    for crop in (target,context):
        pixels=(math.ceil(crop[2]/scale)-math.floor(crop[0]/scale))*(math.ceil(crop[3]/scale)-math.floor(crop[1]/scale))
        if pixels>MAX_CROP_PIXELS:
            return None,'needs_bounded_crop'
    return {'target':target,'context':context,'coordinate_units':'pt','renderer_configuration':dict(CONFIGURATION),
            'max_crop_bytes':MAX_CROP_BYTES,'render_bytes_checked':False},None


def ownership(candidate,words,physical,excluded,native_target_boxes):
    """Test selected word boxes or the explicit physical target; surrounding context cannot imply ownership."""
    if type(candidate) is not dict or type(words) is not list or type(excluded) is not list or type(native_target_boxes) is not list:
        raise ValueError('Exact candidate and selected overlap references required')
    if words:
        return any(word['order'] in excluded for word in words)
    if not box(physical):
        raise ValueError('Explicit physical ownership target required')
    if any(box(value) and max(physical[0],value[0])<min(physical[2],value[2])
           and max(physical[1],value[1])<min(physical[3],value[3]) for value in native_target_boxes):
        return True
    derivation=candidate.get('derivation')
    if derivation is None:
        return False
    return any(max(physical[0],mask['source_bbox'][0])<min(physical[2],mask['source_bbox'][2])
               and max(physical[1],mask['source_bbox'][1])<min(physical[3],mask['source_bbox'][3])
               for mask in derivation['masks'])
