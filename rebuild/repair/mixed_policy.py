"""Validate derived OCR observations against exact native masks and retain uncertainty without approval."""
import math
import re

from rebuild.core.encoding import canonical, digest
from rebuild.native.uncovered import MASK_POLICY,MAX_MASKS,MAX_PIXELS,MAX_WORDS,MAX_TOKEN
from rebuild.repair.scan_policy import decide

RULE_VERSION=2


def request(kind,crop,placement,dimensions):
    """Validate one explicit unresolved crop; no native checkpoint asserts whole-page completeness."""
    if (kind not in ('image','uncovered') or type(crop) is not tuple or len(crop)!=4
            or any(type(n) not in (int,float) or not math.isfinite(n) for n in crop)
            or not 0<=crop[0]<crop[2]<=dimensions[0] or not 0<=crop[1]<crop[3]<=dimensions[1]
            or kind=='image' and (type(placement) is not int or not 0<=placement<128)
            or kind=='uncovered' and placement is not None):
        raise ValueError('Explicit bounded unresolved crop and image placement or uncovered kind required')
    scale=.36
    if (math.ceil(crop[2]/scale)-math.floor(crop[0]/scale))*(math.ceil(crop[3]/scale)-math.floor(crop[1]/scale))>MAX_PIXELS:
        raise ValueError('Mixed crop exceeds the four-million-pixel bound')
    return {'kind':kind,'crop':[float(n) for n in crop],'placement':placement}


def mask_refs(native,crop):
    """Select masks only from current native word evidence, never from caller support claims."""
    refs=[w['order'] for w in native['words'] if max(crop[0],w['bbox'][0])<min(crop[2],w['bbox'][2])
          and max(crop[1],w['bbox'][1])<min(crop[3],w['bbox'][3])]
    return refs if len(refs)<=MAX_MASKS else None


def _masks(candidate,native,refs):
    derivation=candidate.get('derivation')
    if type(derivation) is not dict or any(derivation.get(k)!=v for k,v in MASK_POLICY.items()):
        raise ValueError('Exact inward native-mask recipe required')
    cx0,cy0,cx1,cy1=candidate['rendering']['crop_pixels']
    masks,uncertainties=[],[]
    for ref in refs:
        box=native['words'][ref]['bbox']
        pixels=[max(cx0,math.ceil(box[0]/.36)),max(cy0,math.ceil(box[1]/.36)),min(cx1,math.floor(box[2]/.36)),min(cy1,math.floor(box[3]/.36))]
        if pixels[0]<pixels[2] and pixels[1]<pixels[3]:
            masks.append({'native_word':ref,'pixels':pixels,'source_bbox':box})
            uncertainties.append({'native_word':ref,'pixels':pixels,'code':'non_native_overlap_under_mask_unresolved'})
        else:
            uncertainties.append({'native_word':ref,'code':'native_mask_empty_or_outside_crop'})
    if derivation.get('masks')!=masks or derivation.get('uncertainties')!=uncertainties:
        raise ValueError('Derived masks differ from current native geometry')


def _partial(candidate):
    words=candidate['words']
    orders=candidate.get('word_source_orders')
    pending=candidate.get('pending_token_refs')
    if (type(orders) is not list or len(orders)!=len(words) or any(type(n) is not int or not 0<=n<4096 for n in orders)
            or orders!=sorted(set(orders)) or type(pending) is not list or len(pending)>4096):
        raise ValueError('Exact retained TSV token-order mapping required')
    seen=set(orders)
    for token in pending:
        if (type(token) is not dict or set(token)!={'source_order','bbox','confidence','text_bytes','text_sha256','reason'}
                or type(token['source_order']) is not int or not 0<=token['source_order']<4096 or token['source_order'] in seen
                or type(token['text_bytes']) is not int or not MAX_TOKEN<token['text_bytes']<=2*1024*1024
                or token['reason']!='ocr_token_byte_budget' or not isinstance(token['text_sha256'],str)
                or not re.fullmatch('[a-f0-9]{64}',token['text_sha256'])
                or type(token['bbox']) is not list or len(token['bbox'])!=4
                or any(type(n) not in (int,float) or not math.isfinite(n) for n in token['bbox'])
                or not 0<=token['bbox'][0]<token['bbox'][2]<=candidate['width']+.36
                or not 0<=token['bbox'][1]<token['bbox'][3]<=candidate['height']+.36
                or type(token['confidence']) not in (int,float) or not math.isfinite(token['confidence'])
                or not (0<=token['confidence']<=100 or token['confidence']==-1)):
            raise ValueError('Bounded held-token provenance required')
        seen.add(token['source_order'])
    if seen!=set(range(len(words)+len(pending))):
        raise ValueError('TSV token mapping has an unexplained source gap')


def _overlaps(candidate,native):
    words=candidate['words']
    crop=candidate['rendering']['crop_pdf_points']
    nearby=[w for w in native['words'] if max(crop[0],w['bbox'][0])<min(crop[2],w['bbox'][2]) and max(crop[1],w['bbox'][1])<min(crop[3],w['bbox'][3])]
    if len(nearby)>1024 or len(nearby)*len(words)>2000000:
        raise ValueError('Bounded OCR/native overlap inventory required')
    expected=[]
    for word in words:
        box=word['bbox']
        refs=[w['order'] for w in nearby if max(box[0],w['bbox'][0])<min(box[2],w['bbox'][2]) and max(box[1],w['bbox'][1])<min(box[3],w['bbox'][3])]
        if refs:
            expected.append({'word':word['order'],'native_words':refs[:32],'native_overlap_count':len(refs),'reason':'original_native_geometry_overlap'})
    if candidate.get('overlap_word_refs')!=expected:
        raise ValueError('OCR/native overlap references differ from actual source boxes')
    return [row['word'] for row in expected]


def observations(candidate,context,page,crop,runtime,native,refs,kind):
    """Retain all bounded observations as pending; overlap and held tokens confer no literal support."""
    if type(candidate) is not dict or kind not in ('image','uncovered'):
        raise ValueError('Bounded mixed OCR producer candidate required')
    if any(type(candidate.get(k)) not in (int,float) or abs(candidate[k]-native[k])>.001 for k in ('width','height')):
        raise ValueError('Mixed OCR differs from exact native page geometry')
    if kind=='image':
        decision=decide(candidate,context,page,crop,runtime,native_dimensions=(native['width'],native['height']))
        excluded=[]
    else:
        if (len(canonical(candidate))>2*1024*1024 or candidate.get('native_candidate_sha256')!=digest(canonical(native))
                or candidate.get('ocr_profile')!=runtime or candidate.get('method')!={'name':'tesseract-tsv-native-masked','version':runtime['tool_versions']['tesseract']}
                or candidate.get('configuration')!={'dpi':200,'mask_policy_version':1,'token_policy_version':2,'max_words':MAX_WORDS,'max_token_bytes':MAX_TOKEN,
                    'max_crop_pixels':MAX_PIXELS,'ocr_profile_sha256':digest(canonical(runtime))}
                or any(not isinstance(candidate.get(k),str) or not re.fullmatch('[a-f0-9]{64}',candidate[k]) for k in ('original_render_sha256','ocr_output_sha256'))):
            raise ValueError('Masked OCR differs from its source/native/runtime derivation')
        view={**candidate,'format_version':1,'page_count':context['page_count'],'tool_versions':runtime['tool_versions'],
              'configuration':runtime['configuration'],'method':{'name':'tesseract-tsv','version':runtime['tool_versions']['tesseract']}}
        decision=decide(view,context,page,crop,runtime,native_dimensions=(native['width'],native['height']))
        if len(candidate['words'])>MAX_WORDS or any(len(w['text'].encode())>MAX_TOKEN for w in candidate['words']):
            raise ValueError('Retained masked words exceed producer bounds')
        _partial(candidate)
        _masks(candidate,native,refs)
        excluded=_overlaps(candidate,native)
    decision.update(rule_version=RULE_VERSION,scope='mixed_region_observations_only',excluded_word_orders=excluded,
                    native_preserved=True,page_completeness=False,kind=kind)
    return decision
