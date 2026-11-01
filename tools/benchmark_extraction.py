"""Measure extraction batches without touching the production database or document archive."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
from pathlib import Path
import tempfile
import time

from app.document_quality import page_quality
from app.pdf_text import _bounded_output, native_pdf_pages


class LayoutTimings(logging.Handler):
    def __init__(self):
        super().__init__()
        self.batches = []

    def emit(self, record):
        if record.msg.startswith('layout_batch device='):
            device, pages, admission, processing = record.args
            self.batches.append({'device': device, 'pages': pages, 'admission_seconds': admission,
                                 'processing_seconds': processing})


def benchmark_layout(path, numbers):
    """Compare warmed single-page conversions with a contiguous batch using identical checks."""
    from app.layout_engine import convert_pages
    native = {page['page']: page for page in native_pdf_pages(path)}
    listener = LayoutTimings()
    logger = logging.getLogger('app.layout_engine')
    logger.setLevel(logging.INFO)
    logger.addHandler(listener)
    convert_pages(path, numbers[0], numbers[0])
    reports = []
    for size in (1, len(numbers)):
        listener.batches.clear()
        started = time.monotonic()
        pages = []
        for offset in range(0, len(numbers), size):
            group = numbers[offset:offset + size]
            pages.extend(convert_pages(path, group[0], group[-1]))
        reports.append({'batch_size': size, 'wall_seconds': time.monotonic() - started,
                        'accepted_pages': sum(page_quality(page, 'layout', native[page['page']])['accepted'] for page in pages),
                        'processing_seconds': sum(batch['processing_seconds'] for batch in listener.batches),
                        'admission_seconds': sum(batch['admission_seconds'] for batch in listener.batches),
                        'physical_pages': [page['page'] for page in pages],
                        'devices': sorted({batch['device'] for batch in listener.batches})})
    print(json.dumps({'benchmark': 'layout', 'reports': reports}), flush=True)


def benchmark_ocr(path):
    """Compare sequential and concurrent cold OCR caches on identical page content."""
    from app.pdf_ocr import recognize_page
    body = Path(path).read_bytes()
    reports = []
    with tempfile.TemporaryDirectory(prefix='dentro-ocr-benchmark-') as folder:
        root = Path(folder)
        for workers in (1, 2):
            os.environ['DENTRO_DATA_DIR'] = str(root / f'data-{workers}')
            files = []
            for index in range(4):
                target = root / f'document-{workers}-{index}.pdf'
                target.write_bytes(body + b'\n' * (index + 1))
                files.append(str(target))
            started = time.monotonic()
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(lambda file: recognize_page(file, 1, _bounded_output), files))
            reports.append({'workers': workers, 'seconds': time.monotonic() - started,
                            'confidences': [result['confidence'] for result in results],
                            'identical_text': len({result['text'] for result in results}) == 1,
                            'cold_pages': sum(not result.get('cached', False) for result in results)})
    print(json.dumps({'benchmark': 'ocr', 'reports': reports}), flush=True)


def benchmark_vision(path):
    """Compare model loading for two small-page requests with and without lease-scoped reuse."""
    from app.document_stages import _vision_payload, decode_vision_response, VisionResponseError
    from runtime.inference_gateway import infer, infer_batch
    requests = [_vision_payload(path, 1), _vision_payload(path, 1)]
    for request in requests:
        request['options']['num_predict'] = 512
    reports = []
    for batch in (False, True):
        started = time.monotonic()
        results = infer_batch(requests) if batch else [{'response': infer(request)} for request in requests]
        responses = [result['response'] for result in results if 'response' in result]
        valid = 0
        for response in responses:
            try:
                decode_vision_response(json.dumps(response))
                valid += 1
            except VisionResponseError:
                pass
        reports.append({'batch': batch, 'wall_seconds': time.monotonic() - started,
                        'completed_requests': len(responses), 'valid_response_shapes': valid,
                        'load_seconds': sum(response.get('load_duration', 0) for response in responses) / 1e9,
                        'model_seconds': sum(response.get('total_duration', 0) for response in responses) / 1e9})
    print(json.dumps({'benchmark': 'vision', 'prediction_limit': 512, 'reports': reports}), flush=True)


def main():
    """Run an explicit benchmark against an operator-selected PDF."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('layout', 'ocr', 'vision'))
    parser.add_argument('pdf')
    parser.add_argument('--start', type=int, default=1)
    parser.add_argument('--pages', type=int, default=4)
    args = parser.parse_args()
    if args.start < 1 or not 1 <= args.pages <= 16:
        parser.error('Choose a positive start and between one and sixteen pages')
    if args.stage == 'layout':
        benchmark_layout(args.pdf, list(range(args.start, args.start + args.pages)))
    elif args.stage == 'ocr':
        benchmark_ocr(args.pdf)
    else:
        benchmark_vision(args.pdf)


if __name__ == '__main__':
    main()
