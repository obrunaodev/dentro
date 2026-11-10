"""Compute an untrusted page-validation proposal in an isolated CPU child."""
import json
import os
import sys
import tempfile


MAX_INPUT_BYTES = 12 * 1024 * 1024


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def main():
    """Recompute one proposal without reusing an external OCR cache."""
    if len(sys.argv) != 3:
        raise ValueError('Expected PDF and input paths')
    with open(sys.argv[2], 'rb') as source:
        raw = source.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError('Page-validation input exceeds limit')
    request = json.loads(raw, object_pairs_hook=_unique_object,
                         parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Invalid JSON constant')))
    if not isinstance(request, dict) or set(request) not in ({'digest','candidate','native'},{'digest','candidate','native','stage'}):
        raise ValueError('Invalid page-validation request')
    os.environ['CUDA_VISIBLE_DEVICES'] = ''
    with tempfile.TemporaryDirectory(prefix='dentro-validation-ocr-') as directory:
        # The source cache is not a trusted independent OCR receipt.
        os.environ['DENTRO_DATA_DIR'] = directory
        from .page_validation_proposal import propose_page_validation
        from .positional_url_evidence import pinned_pdf
        from pypdf import PdfReader
        from pathlib import Path
        with pinned_pdf(sys.argv[1],request['digest']) as pinned:
            total=len(PdfReader(pinned).pages)
            if not 1 <= total <= 10000:
                raise ValueError('Invalid physical PDF page count')
            proposal = propose_page_validation(pinned,request['digest'],request['candidate'],request['native'],request.get('stage','vision'))
            proposal['document_bounds']={'sha256':request['digest'],'total_pages':total,'bytes':Path(pinned).stat().st_size}
    print(json.dumps(proposal, ensure_ascii=False, allow_nan=False, separators=(',', ':')), flush=True)


if __name__ == '__main__':
    main()
