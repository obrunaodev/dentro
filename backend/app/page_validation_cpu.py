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
    if not isinstance(request, dict) or set(request) != {'digest', 'candidate', 'native'}:
        raise ValueError('Invalid page-validation request')
    os.environ['CUDA_VISIBLE_DEVICES'] = ''
    with tempfile.TemporaryDirectory(prefix='dentro-validation-ocr-') as directory:
        # The source cache is not a trusted independent OCR receipt.
        os.environ['DENTRO_DATA_DIR'] = directory
        from .page_validation_proposal import propose_vision_validation
        proposal = propose_vision_validation(sys.argv[1], request['digest'], request['candidate'], request['native'])
    print(json.dumps(proposal, ensure_ascii=False, allow_nan=False, separators=(',', ':')), flush=True)


if __name__ == '__main__':
    main()
