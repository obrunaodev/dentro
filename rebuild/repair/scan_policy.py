"""Bound OCR observations without inferring literal or semantic truth from confidence."""
import math
import re

from rebuild.institutions.source import canonical

RULE_VERSION = 1


def _rendering(candidate,crop):
    rendering = candidate.get('rendering')
    if type(rendering) is not dict:
        raise ValueError('OCR render/crop identity required')
    keys = ('pixel_width','pixel_height','cropped_pixel_width','cropped_pixel_height')
    if any(type(rendering.get(key)) is not int or rendering[key]<=0 for key in keys):
        raise ValueError('Positive OCR raster geometry required')
    if rendering['pixel_width']*rendering['pixel_height']>20000000:
        raise ValueError('OCR raster pixel bound exceeded')
    expected = [math.ceil(candidate[key]*candidate['configuration']['dpi']/72) for key in ('width','height')]
    if any(abs(rendering[key]-value)>1 for key,value in zip(('pixel_width','pixel_height'),expected)):
        raise ValueError('OCR raster differs from the reported PDF dimensions')
    box = rendering.get('crop_pixels')
    if type(box) is not list or len(box)!=4 or any(type(n) is not int for n in box):
        raise ValueError('Integer OCR pixel crop required')
    x0,y0,x1,y1 = box
    if (not 0<=x0<x1<=rendering['pixel_width'] or not 0<=y0<y1<=rendering['pixel_height']
            or [x1-x0,y1-y0]!=[rendering['cropped_pixel_width'],rendering['cropped_pixel_height']]):
        raise ValueError('OCR crop escapes its exact raster')
    scale = 72/candidate['configuration']['dpi']
    if rendering.get('crop_pdf_points')!=[round(n*scale,6) for n in box]:
        raise ValueError('OCR pixel-to-page mapping differs')
    requested = candidate.get('requested_crop')
    if (type(requested) is not list or len(requested)!=4
            or any(type(n) not in (int,float) or not math.isfinite(n) for n in requested)
            or crop is not None and requested!=list(crop)):
        raise ValueError('OCR requested crop differs')
    if crop is None and requested!=[0.0,0.0,candidate['width'],candidate['height']]:
        raise ValueError('Full-page OCR returned a cropped source region')
    expected_box = [math.floor(requested[0]/scale),math.floor(requested[1]/scale),
                    min(rendering['pixel_width'],math.ceil(requested[2]/scale)),
                    min(rendering['pixel_height'],math.ceil(requested[3]/scale))]
    if box!=expected_box:
        raise ValueError('Actual OCR crop does not round out the requested source region')


def decide(candidate,context,page,crop,runtime,*,native_dimensions):
    """Preserve every OCR observation while requiring independent literal support for all words."""
    if type(candidate) is not dict or len(canonical(candidate))>16*1024*1024:
        raise ValueError('Bounded OCR candidate required')
    if (type(candidate.get('format_version')) is not int or candidate['format_version']!=1
            or candidate.get('document_sha256')!=context['content_digest'] or type(candidate.get('page')) is not int
            or candidate['page']!=page or type(candidate.get('page_count')) is not int or candidate['page_count']!=context['page_count']
            or candidate.get('units')!='pt' or candidate.get('tool_versions')!=runtime['tool_versions']
            or candidate.get('configuration')!=runtime['configuration'] or candidate.get('method')!={'name':'tesseract-tsv','version':runtime['tool_versions']['tesseract']}
            or candidate.get('state') not in ('ocr_candidate','unresolved')
            or not isinstance(candidate.get('render_sha256'),str) or not re.fullmatch(r'[a-f0-9]{64}',candidate['render_sha256'])):
        raise ValueError('OCR candidate differs from its exact source/page/runtime context')
    if crop is not None and candidate.get('requested_crop')!=list(crop):
        raise ValueError('OCR candidate belongs to a different requested crop')
    dimensions = (candidate.get('width'),candidate.get('height'))
    if any(type(value) not in (int,float) or not math.isfinite(value) or not 0<value<=1000000 for value in dimensions):
        raise ValueError('Finite OCR page dimensions required')
    if (type(native_dimensions) not in (tuple,list) or len(native_dimensions)!=2
            or any(type(n) not in (int,float) or not math.isfinite(n) for n in native_dimensions)):
        raise ValueError('Current native page geometry required')
    # Tool metadata print precision varies. Bound their decimal rounding gap to
    # 0.005 + 0.00005 pt; this is geometry tolerance, not an OCR score.
    if any(abs(actual-native)>0.00505+1e-9 for actual,native in zip(dimensions,native_dimensions)):
        raise ValueError('OCR dimensions differ from current native page geometry')
    words = candidate.get('words')
    if type(words) is not list or len(words)>100000 or type(candidate.get('issues')) is not list:
        raise ValueError('Bounded OCR words/issues required')
    _rendering(candidate,crop)
    numeric,ordinal,missing,geometry = [],[],[],[]
    for order,word in enumerate(words):
        if (type(word) is not dict or set(word)!={'order','text','confidence','bbox'} or type(word['order']) is not int or word['order']!=order
                or not isinstance(word['text'],str) or not 0<len(word['text'])<=10000
                or type(word['confidence']) not in (int,float) or not math.isfinite(word['confidence'])
                or not (0<=word['confidence']<=100 or word['confidence']==-1)
                or type(word['bbox']) is not list or len(word['bbox'])!=4
                or any(type(n) not in (int,float) or not math.isfinite(n) for n in word['bbox'])):
            raise ValueError('Invalid OCR word identity, geometry or raw confidence')
        x0,y0,x1,y1 = word['bbox']
        actual = candidate['rendering']['crop_pdf_points']
        if not actual[0]<=x0<x1<=actual[2] or not actual[1]<=y0<y1<=actual[3]:
            raise ValueError('OCR word escapes the actual rendered crop')
        if not 0<=x0<x1<=dimensions[0] or not 0<=y0<y1<=dimensions[1]:
            geometry.append(order)
        if any(char.isdigit() for char in word['text']):
            numeric.append(order)
        if any(char in 'ºª' for char in word['text']):
            ordinal.append(order)
        if word['confidence']==-1:
            missing.append(order)
    return {'rule_version':RULE_VERSION,'scope':'ocr_observations_only','fact_approval':False,'literal_verified':False,
            'accepted_word_orders':[],'pending_word_ranges':[{'start':0,'end_exclusive':len(words),'reason':'independent_literal_support_required'}] if words else [],
            'numeric_word_orders':numeric,'ordinal_word_orders':ordinal,'missing_confidence_word_orders':missing,
            'geometry_word_orders':geometry,
            'source_issues':candidate['issues'],'render_sha256':candidate['render_sha256'],
            'requested_crop':candidate['requested_crop'],'actual_crop':candidate['rendering']['crop_pdf_points'],
            'next_step':'independent_literal_review' if words else 'deterministic_recovery_required'}
