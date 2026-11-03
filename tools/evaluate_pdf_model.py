"""Evaluate a configured vision model against explicit PDF facts and the production OCR checks."""
import argparse
import json
import os
from pathlib import Path
import re
import time
import unicodedata


def check_required_text(text, required):
    """Check independently supplied facts without relaxing numbers or claiming complete transcription."""
    if (not isinstance(text, str) or not isinstance(required, list) or not required
            or any(not isinstance(value, str) or not value.strip() for value in required)):
        raise ValueError('Text and a nonempty list of reference facts are required')

    def normalized(value):
        value = ''.join(c for c in unicodedata.normalize('NFKD', value) if not unicodedata.combining(c))
        return ' '.join(value.casefold().split())

    observed = normalized(text)
    missing = [value for value in required
               if re.search(r'(?<!\w)' + re.escape(normalized(value)) + r'(?!\w)', observed) is None]
    return {'checked_facts': len(required), 'missing_facts': missing, 'all_facts_present': not missing}


def load_cases(path):
    """Load bounded, uniquely identified PDF cases with facts supplied independently of the model."""
    if not isinstance(path, Path):
        raise ValueError('An evaluation manifest path is required')
    cases = json.loads(path.read_text())
    if not isinstance(cases, list) or not 1 <= len(cases) <= 16:
        raise ValueError('Supply between one and sixteen evaluation cases')
    identifiers = set()
    for case in cases:
        if (not isinstance(case, dict) or not isinstance(case.get('id'), str) or not case['id'].strip()
                or case['id'] in identifiers or not isinstance(case.get('pdf'), str) or not case['pdf'].strip()
                or type(case.get('page')) is not int or case['page'] < 1):
            raise ValueError('Invalid or duplicate PDF evaluation case')
        check_required_text('', case.get('required_text'))
        case['pdf'] = str((path.parent / case['pdf']).resolve(strict=True))
        if not Path(case['pdf']).is_file():
            raise ValueError('Evaluation PDFs must be files')
        identifiers.add(case['id'])
    return cases


def _evaluate_case(case):
    from app.document_quality import page_quality
    from app.document_stages import _vision_payload, _verified_vision_page, decode_vision_response
    from app.pdf_text import native_pdf_page
    from runtime.inference_gateway import infer

    payload = _vision_payload(case['pdf'], case['page'])
    started = time.monotonic()
    result = infer(payload)
    content = decode_vision_response(json.dumps(result))
    page = _verified_vision_page(case['pdf'], case['page'], content, payload['model'])
    original = native_pdf_page(case['pdf'], case['page'])
    return {'id': case['id'], 'page': case['page'], 'wall_seconds': time.monotonic() - started,
            'text': page['text'], 'uncertain': content['uncertain'],
            'reference_checks': check_required_text(page['text'], case['required_text']),
            'production_validation': page_quality(page, 'vision', original),
            'model_duration_seconds': result.get('total_duration', 0) / 1e9,
            'load_duration_seconds': result.get('load_duration', 0) / 1e9,
            'output_tokens': result.get('eval_count'), 'done_reason': result.get('done_reason')}


def save_report(path, report):
    """Checkpoint private evaluation results after each case without using the production database."""
    if not isinstance(path, Path) or not isinstance(report, dict):
        raise ValueError('Invalid evaluation report')
    temporary = path.with_suffix('.pending')
    with temporary.open('x') as stream:
        temporary.chmod(0o600)
        json.dump(report, stream, ensure_ascii=False, indent=2)
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cases', type=Path)
    parser.add_argument('--model', required=True)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if not args.model.strip() or args.output.exists() or args.output.with_suffix('.pending').exists():
        parser.error('Use a model name and a new output path')
    cases = load_cases(args.cases)
    os.environ['DENTRO_VISION_MODEL'] = args.model
    report = {'model': args.model, 'scope': 'Selected reference facts and existing production checks', 'cases': []}
    save_report(args.output, report)
    from app.document_stages import VisionResponseError, VisionServiceUnavailable
    from runtime.gpu_lock import GPUBusy
    for case in cases:
        try:
            result = _evaluate_case(case)
        except (OSError, ValueError, VisionResponseError, VisionServiceUnavailable, GPUBusy) as error:
            result = {'id': case['id'], 'error_kind': type(error).__name__, 'error': str(error)}
        report['cases'].append(result)
        save_report(args.output, report)
        print(json.dumps({key: value for key, value in result.items() if key != 'text'}), flush=True)


if __name__ == '__main__':
    main()
