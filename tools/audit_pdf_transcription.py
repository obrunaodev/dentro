"""Audit transcription failures without changing weights or production acceptance rules."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import tempfile


def compare_text(candidate, reference):
    """Report lexical and numeric disagreements, not a claim of transcription accuracy."""
    if not isinstance(candidate, str) or not isinstance(reference, str):
        raise ValueError('Candidate and reference must be text')
    words = lambda text: set(re.findall(r'\w+', text.casefold()))
    numbers = lambda text: set(re.findall(r'\d+', text))
    found, expected = words(candidate), words(reference)
    shared = found & expected
    return {
        'candidate_word_agreement': len(shared) / len(found) if found else None,
        'reference_word_coverage': len(shared) / len(expected) if expected else None,
        'candidate_only_numbers': sorted(numbers(candidate) - numbers(reference)),
        'reference_only_numbers': sorted(numbers(reference) - numbers(candidate)),
        'candidate_only_words': sorted(found - expected),
    }


def consecutive_repetition(text, minimum_words=8, maximum_words=32):
    """Find consecutive repeated word blocks; recurring headers alone are not loops."""
    if (not isinstance(text, str) or type(minimum_words) is not int
            or type(maximum_words) is not int or not 2 <= minimum_words <= maximum_words <= 64):
        raise ValueError('Invalid repetition audit input')
    tokens = re.findall(r'\w+', text.casefold())
    best = None
    for width in range(minimum_words, maximum_words + 1):
        for start in range(len(tokens) - width * 3 + 1):
            block = tokens[start:start + width]
            count = 1
            while tokens[start + count * width:start + (count + 1) * width] == block:
                count += 1
            if count >= 3 and (best is None or width * count > best['repeated_words']):
                best = {'start_word': start, 'block_words': width, 'repeats': count,
                        'repeated_words': width * count, 'phrase': ' '.join(block)}
    return {'words': len(tokens), 'longest_consecutive_run': best,
            'scope': 'Exact word blocks repeated at least three times; other looping is not excluded'}


def audit_transcriptions(transcriptions, native, ocr):
    """Compare named candidates with two independent references and expose rejection inputs."""
    if (not isinstance(transcriptions, dict) or not transcriptions
            or any(not isinstance(name, str) or not name or not isinstance(text, str)
                   for name, text in transcriptions.items())
            or not isinstance(native, str) or not isinstance(ocr, dict)
            or not isinstance(ocr.get('text'), str)
            or type(ocr.get('confidence')) not in (int, float)
            or not math.isfinite(ocr['confidence']) or not 0 <= ocr['confidence'] <= 100):
        raise ValueError('Invalid transcription audit data')
    results = {}
    for name, text in transcriptions.items():
        against_ocr = compare_text(text, ocr['text'])
        against_native = compare_text(text, native)
        results[name] = {
            'characters': len(text), 'repetition': consecutive_repetition(text),
            'against_native': against_native, 'against_ocr': against_ocr,
            'numbers_absent_from_both': sorted(set(against_ocr['candidate_only_numbers'])
                                             & set(against_native['candidate_only_numbers'])),
            'ocr_confidence': ocr['confidence'],
        }
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pdf', required=True, type=Path)
    parser.add_argument('--page', required=True, type=int)
    parser.add_argument('--transcriptions', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.page < 1 or not args.pdf.is_file() or args.output.exists():
        parser.error('Use an existing PDF, a positive page number and a new output path')
    transcriptions = json.loads(args.transcriptions.read_text())
    from app.pdf_text import native_pdf_page, _bounded_output
    from app.pdf_ocr import recognize_page

    with tempfile.TemporaryDirectory(prefix='dentro-weight-audit-') as folder:
        os.environ['DENTRO_DATA_DIR'] = folder
        native = native_pdf_page(str(args.pdf), args.page)['text']
        ocr = recognize_page(str(args.pdf), args.page, _bounded_output)
    if ocr is None:
        parser.error('Independent OCR is unavailable')
    report = {'page': args.page, 'native_text': native, 'ocr': ocr,
              'reference_repetition': {'native': consecutive_repetition(native),
                                       'ocr': consecutive_repetition(ocr['text'])},
              'results': audit_transcriptions(transcriptions, native, ocr)}
    with args.output.open('x') as stream:
        args.output.chmod(0o600)
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps({name: {'characters': item['characters'],
        'consecutive_repetition': item['repetition']['longest_consecutive_run'],
        'numbers_absent_from_both': item['numbers_absent_from_both'],
        'ocr_word_agreement': item['against_ocr']['candidate_word_agreement']}
        for name, item in report['results'].items()}, ensure_ascii=False))


if __name__ == '__main__':
    main()
