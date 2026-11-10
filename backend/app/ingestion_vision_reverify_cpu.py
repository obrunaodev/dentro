"""Reverify one retained public vision page without invoking an inference model."""
import json
import os
import sys


def main():
    """Run the existing independent OCR checks in a bounded CPU child."""
    os.environ['CUDA_VISIBLE_DEVICES'] = ''
    from .document_quality import page_quality
    from .document_stages import _verified_vision_page
    with open(sys.argv[2], encoding='utf-8') as source:
        saved = json.load(source)
    previous, native = saved['page'], saved['native']
    page = _verified_vision_page(sys.argv[1], previous['page'],
        {'text': previous['text'], 'uncertain': previous['uncertain']}, previous['model'])
    if 'vision_regions' in previous:
        page['vision_regions'] = previous['vision_regions']
    print(json.dumps({'page': page, 'validation': page_quality(page, 'vision', native)},
                     ensure_ascii=False, allow_nan=False), flush=True)


if __name__ == '__main__':
    main()
