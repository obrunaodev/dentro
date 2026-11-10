"""Reverify one retained public vision page without invoking an inference model."""
import json
import os
import sys


def main():
    """Run the existing independent OCR checks in a bounded CPU child."""
    os.environ['CUDA_VISIBLE_DEVICES'] = ''
    from .document_quality import page_quality
    from .document_stages import _verified_vision_page
    from .positional_url_evidence import pinned_pdf, quality_with_url_proof
    with open(sys.argv[2], encoding='utf-8') as source:
        saved = json.load(source)
    previous, native = saved['page'], saved['native']
    content = {'text': previous['text'], 'uncertain': previous['uncertain']}
    if 'digest' in saved:
        with pinned_pdf(sys.argv[1], saved['digest']) as pinned:
            page = _verified_vision_page(pinned, previous['page'], content, previous['model'])
            candidate, proof_check = quality_with_url_proof(pinned, saved['digest'], page, native)
            if proof_check.get('reason') == 'url_continuation_verified':
                page['url_continuation_proof'] = candidate['url_continuation_proof']
    else:
        page = _verified_vision_page(sys.argv[1], previous['page'], content, previous['model'])
    if 'vision_regions' in previous:
        page['vision_regions'] = previous['vision_regions']
    print(json.dumps({'page': page, 'validation': page_quality(page, 'vision', native)},
                     ensure_ascii=False, allow_nan=False), flush=True)


if __name__ == '__main__':
    main()
