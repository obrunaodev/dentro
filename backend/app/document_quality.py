"""Conservative, reproducible page checks independent of an extraction model's self-assessment."""
import re
import os
import math

POLICY_VERSION = 1
STAGES = ('native', 'layout', 'ocr', 'vision')

# Unicode treats ordinal signs as word characters; they still delimit printed numbers.
NUMBER = re.compile(r'(?:(?<!\w)|(?<=[ºª]))\d+(?:[.,/]\d+)*(?=\b|[ºª])')


def ready_for_publication(document):
    """Require the current validation policy for archived full PDFs during progressive rollout."""
    if not isinstance(document, dict):
        raise ValueError('Invalid publication document')
    if (os.environ.get('DENTRO_REQUIRE_VALIDATED_PDF') != '1' or not document.get('archive_key')
            or document.get('media_type') != 'application/pdf' or document.get('act_isolated')
            or document.get('kind') == 'gazette_page'):
        return True
    validation = document.get('validation', {})
    return (document.get('validation_policy') == POLICY_VERSION and validation.get('unresolved_pages') == []
            and validation.get('accepted_pages') == validation.get('total_pages')
            and type(validation.get('total_pages')) is int and validation['total_pages'] > 0)


def validated_publication_evidence(document):
    """Expose only accepted pages when required facts can precede complete PDF extraction."""
    if not isinstance(document, dict):
        raise ValueError('Invalid progressive publication document')
    if document.get('status') == 'extracted' and ready_for_publication(document):
        return document
    if (os.environ.get('DENTRO_PROGRESSIVE_PUBLICATION') != '1'
            or document.get('validation_policy') != POLICY_VERSION):
        return None
    validation = document.get('validation', {})
    total = validation.get('total_pages')
    pages = [page for page in document.get('pages', []) if page.get('validation', {}).get('accepted') is True]
    if type(total) is not int or total < 1 or not pages or any(
            type(page.get('page')) is not int or not 1 <= page['page'] <= total for page in pages):
        return None
    return {**document, 'pages': pages, 'publication_coverage': {'status': 'partial',
        'accepted_pages': len(pages), 'total_pages': total,
        'unresolved_pages': validation.get('unresolved_pages', []), 'policy_version': POLICY_VERSION}}


def page_quality(page, stage, original=None):
    """Require legible content and preserve native numeric evidence during escalation."""
    if (not isinstance(page, dict) or type(page.get('page')) is not int or page['page'] < 1
            or not isinstance(page.get('text'), str) or stage not in STAGES):
        raise ValueError('Invalid document page candidate')
    text = page['text']
    if page.get('blank_confirmed') is True and not text.strip():
        return {'accepted': True, 'reason': 'empty_content_stream', 'stage': stage}
    letters = sum(character.isalpha() for character in text)
    damaged = text.count('\ufffd') > max(1, len(text) // 200) or '(cid:' in text
    if letters < 10 or damaged:
        return {'accepted': False, 'reason': 'sparse_or_damaged_text', 'stage': stage}
    if stage == 'native' and letters < 40:
        return {'accepted': False, 'reason': 'sparse_native_layer', 'stage': stage}
    if stage == 'native' and page.get('native_verification', {}).get('secondary_parser_error'):
        return {'accepted': False, 'reason': 'secondary_parser_unavailable', 'stage': stage}
    if stage == 'native' and page.get('native_verification', {}).get('large_image_region'):
        return {'accepted': False, 'reason': 'substantial_image_content', 'stage': stage}
    if stage == 'native' and page.get('native_verification', {}).get('missing_numeric_tokens'):
        return {'accepted': False, 'reason': 'native_parsers_disagree_on_numbers', 'stage': stage}
    columns = [line for line in text.splitlines() if len(re.split(r'\s{3,}', line.strip())) >= 3]
    if stage == 'native' and len(columns) >= 2:
        return {'accepted': False, 'reason': 'table_or_column_layout', 'stage': stage}
    if stage == 'ocr' and page.get('ocr_confidence', 0) < 75:
        return {'accepted': False, 'reason': 'low_ocr_confidence', 'stage': stage}
    if stage == 'vision' and page.get('independent_verification') is not True:
        return {'accepted': False, 'reason': 'vision_not_independently_verified', 'stage': stage}
    if original is not None and sum(c.isalpha() for c in original['text']) >= 40:
        numbers = lambda value: set(NUMBER.findall(value))
        if not numbers(original['text']).issubset(numbers(text)):
            return {'accepted': False, 'reason': 'numeric_evidence_missing', 'stage': stage}
    return {'accepted': True, 'reason': 'automatic_quality_checks_passed', 'stage': stage}


def vision_verification(text, ocr, confirmed_numbers=()):
    """Report OCR agreement, accepting additional numbers only from independent regional evidence."""
    if (not isinstance(text, str) or not isinstance(ocr, dict) or not isinstance(ocr.get('text'), str)
            or not isinstance(confirmed_numbers, (list, tuple))
            or any(not isinstance(value, str) or not value.isdecimal() for value in confirmed_numbers)):
        raise ValueError('Invalid vision verification input')
    confidence = ocr.get('confidence', 0)
    if type(confidence) not in (int, float) or not math.isfinite(confidence) or not 0 <= confidence <= 100:
        raise ValueError('Invalid OCR confidence')
    words = set(re.findall(r'\w+', text.casefold()))
    observed = set(re.findall(r'\w+', ocr['text'].casefold()))
    agreement = len(words & observed) / len(words) if words else 0
    missing = set(re.findall(r'\d+', text)) - set(re.findall(r'\d+', ocr['text'])) - set(confirmed_numbers)
    sufficient = len(words) >= 5 and agreement >= .9 and confidence >= 75
    return {'accepted': sufficient and not missing, 'word_agreement': agreement,
            'ocr_confidence': confidence, 'missing_numbers': sorted(missing), 'sufficient_words': sufficient}


def corroborates_vision(text, ocr):
    """Require independent full-page OCR agreement before accepting model transcription."""
    return vision_verification(text, ocr)['accepted']
