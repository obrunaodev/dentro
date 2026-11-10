"""Collect evidence and assess uncommitted vision validation proposals."""
from collections import Counter

from .document_quality import page_quality
from .document_stages import _verified_vision_page
from .pdf_text import native_pdf_page
from .positional_url_evidence import NUMBER, pinned_pdf, quality_with_url_proof


def collect_vision_evidence(path, digest, candidate, native):
    """Collect fresh OCR and positional evidence against the pinned PDF bytes."""
    if (not isinstance(candidate, dict) or not isinstance(native, dict)
            or type(candidate.get('page')) is not int or candidate['page'] < 1
            or native.get('page') != candidate['page'] or not isinstance(native.get('text'), str)
            or not isinstance(candidate.get('text'), str) or type(candidate.get('uncertain')) is not bool
            or not isinstance(candidate.get('model'), str) or not candidate['model']
            or len(candidate['text'].encode('utf-8')) > 512 * 1024
            or len(native['text'].encode('utf-8')) > 10 * 1024 * 1024):
        raise ValueError('Invalid vision proposal inputs')
    with pinned_pdf(path, digest) as pinned:
        if native_pdf_page(pinned, candidate['page'])['text'] != native['text']:
            return {'native_matches': False}
        content = {'text': candidate['text'], 'uncertain': candidate['uncertain']}
        checked = _verified_vision_page(pinned, candidate['page'], content, candidate['model'], retain_evidence=True)
        evidence = {'native_matches': True, 'checked': checked, 'native': native}
        if checked['independent_verification'] and page_quality(checked, 'vision', native)['reason'] == 'numeric_evidence_missing':
            checked, proof_check = quality_with_url_proof(pinned, digest, checked, native)
            evidence.update(checked=checked, proof_check=proof_check)
        return evidence


def assess_vision_evidence(evidence):
    """Evaluate collected evidence without performing I/O or granting trusted acceptance."""
    if not isinstance(evidence, dict) or type(evidence.get('native_matches')) is not bool:
        raise ValueError('Invalid vision evidence')
    if not evidence['native_matches']:
        return {'outcome': 'unresolved', 'reason': 'native_evidence_changed'}
    checked, native = evidence['checked'], evidence['native']
    if not checked['independent_verification']:
        return {'outcome': 'unresolved', 'reason': 'independent_ocr_not_verified',
                'verification': checked['verification']}
    check = page_quality(checked, 'vision', native)
    missing = Counter(NUMBER.findall(native['text'])) - Counter(NUMBER.findall(checked['text']))
    if not missing:
        return {'outcome': 'accepted' if check['accepted'] else 'rejected', 'reason': check['reason'],
                'verification': checked['verification']}
    if check['reason'] != 'numeric_evidence_missing':
        return {'outcome': 'rejected', 'reason': 'numeric_occurrence_missing',
                'verification': checked['verification']}
    proof_check = evidence.get('proof_check', {'accepted': False, 'reason': 'numeric_evidence_missing'})
    if not proof_check['accepted']:
        return {'outcome': 'rejected', 'reason': proof_check['reason'], 'verification': checked['verification']}
    return {'outcome': 'accepted', 'reason': proof_check['reason'], 'verification': checked['verification'],
            'url_continuation_proof': checked['url_continuation_proof']}


def propose_vision_validation(path, digest, candidate, native):
    """Collect and assess evidence; the result is a proposal and does not grant acceptance."""
    evidence = collect_vision_evidence(path, digest, candidate, native)
    proposal = assess_vision_evidence(evidence)
    if 'checked' in evidence:
        proposal['independent_ocr'] = evidence['checked']['independent_ocr']
    return proposal
