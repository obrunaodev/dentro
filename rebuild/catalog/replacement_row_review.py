"""Resolve current native frames and independent reviewed scan transcriptions."""

import re

from rebuild.extraction.queue import StaleWork, _identity
from rebuild.core.encoding import canonical, digest
from rebuild.repair.scan import _page, _verified_payload
from rebuild.repair.scan_policy import RULE_VERSION, decide
from rebuild.catalog.act_evidence import _bounded_payloads, _native_window_locked, _project_pages
from rebuild.catalog.replacement_row_policy import rectangle, region


def validate_part(part, *, scanned):
    """Check one reference-only native selection or a bounded scan transcription."""
    fields = {'page','box','candidate_id','render_sha256','text'} if scanned else {'page','box'}
    if (type(part) is not dict or set(part)!=fields or type(part['page']) is not int
            or not 1<=part['page']<=2000):
        raise ValueError('A bounded original PDF page selection is required')
    rectangle(part['box'])
    if scanned:
        for key in ('candidate_id','render_sha256'):
            _identity(part[key])
        text = part['text']
        if not isinstance(text,str) or not 1<=len(text)<=850 or not text.isprintable() or text!=text.strip():
            raise ValueError('Exact bounded reviewed scan transcription required')


def native_page(connection, window):
    """Recheck and return the exact native checkpoint under the surrounding authority locks."""
    page, = window.pages
    if window.reasons[page] is not None:
        raise StaleWork('Required native evidence page is unresolved')
    payloads = _bounded_payloads(connection,[window.checkpoints[page]])
    selected, = _project_pages(window.pages,window.checkpoints,window.reasons,payloads,window.context)
    if selected['state']!='native_evidence':
        raise StaleWork('Required native checkpoint differs from accepted evidence')
    return selected


def _scan_page(connection, window, parts):
    page, = window.pages
    run = window.source.run_id
    context,native_id,mode,dimensions = _page(connection,run,page)
    identity = next(iter(parts.values()))['candidate_id']
    if (mode!='scan_eligible' or context!=window.context
            or any(part['candidate_id']!=identity for part in parts.values())):
        raise StaleWork('One current original scan page and OCR observation are required')
    row = connection.execute('''SELECT c.cache_key,c.runtime_digest,c.runtime_identity,c.candidate,d.decision
        FROM public.dentro_iaia_ocr_candidate c JOIN public.dentro_iaia_ocr_observation_decision d
          ON d.ocr_candidate_id=c.candidate_id AND d.native_candidate_id=%s
           AND d.native_policy_revision=%s AND d.rule_version=%s
        WHERE c.candidate_id=%s AND c.content_digest=%s AND c.page=%s''',
        (native_id,context['policy_revision'],RULE_VERSION,identity,context['content_digest'],page)).fetchone()
    if row is None:
        raise StaleWork('Required original OCR observation no longer matches the scan checkpoint')
    cache_key,runtime_digest,runtime,candidate,decision = row
    _verified_payload((identity,cache_key,runtime_digest,runtime,candidate),runtime,runtime_digest)
    render = candidate['render_sha256']
    if (digest(canonical(runtime))!=runtime_digest
            or decide(candidate,context,page,None,runtime,native_dimensions=dimensions)!=decision
            or any(part['render_sha256']!=render or
            part['box'][2]>dimensions[0] or part['box'][3]>dimensions[1] for part in parts.values())):
        raise ValueError('Reviewed scan selections must select one exact full-page render')
    result = {}
    for name,part in parts.items():
        left,top,right,bottom = part['box']
        words = [word for word in candidate['words'] if left<word['bbox'][2] and top<word['bbox'][3]
                 and word['bbox'][0]<right and word['bbox'][1]<bottom]
        if not words:
            raise ValueError('Reviewed scan selection has no OCR observations at its physical location')
        if name=='seal':
            observed = [word['text'] for word in words if re.fullmatch('[0-9]{6,20}',word['text'])]
            if observed != [part['text'].split()[-1]]:
                raise ValueError('The reviewed SEI document number disagrees with its independent scan observation')
        result[name] = {**part,'native_candidate_id':native_id,'runtime_digest':runtime_digest,
                        'literal_basis':'reviewed_pixels','observed_word_orders':[word['order'] for word in words]}
    return result


def document(connection, nomination, *, scanned=False):
    """Bind each selected region to the same current D1 origin and D2/D3 evidence."""
    parts = nomination['parts']
    windows,proofs = {},{}
    for page in sorted({part['page'] for part in parts.values()}):
        side = {name:part for name,part in parts.items() if part['page']==page}
        window = _native_window_locked(connection,nomination['run_id'],nomination['origin_id'],page,1)
        if scanned:
            proofs.update(_scan_page(connection,window,side))
        else:
            native = native_page(connection,window)
            proofs.update({name:region(native,part['box']) for name,part in side.items()})
        windows[page] = window
    return next(iter(windows.values())),proofs
