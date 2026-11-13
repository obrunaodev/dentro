"""Keep document models warm while yielding GPU memory between bounded batches."""
from contextlib import contextmanager, ExitStack
from functools import lru_cache
import logging
import os
from pathlib import Path
import re
import threading
import time

from .pdf_text import ExtractionError

_conversion_lock = threading.Lock()
_logger = logging.getLogger(__name__)
if os.environ.get('DENTRO_LAYOUT_METRICS') == '1':
    _logger.setLevel(logging.INFO)
    _logger.addHandler(logging.StreamHandler())
    _logger.propagate = False


@lru_cache(maxsize=2)
def _converter(device):
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TesseractCliOcrOptions, AcceleratorOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    options = PdfPipelineOptions(artifacts_path=Path(os.environ['DOCLING_ARTIFACTS_PATH']),
        do_table_structure=True, do_ocr=True, document_timeout=180)
    options.ocr_options = TesseractCliOcrOptions(lang=['por', 'eng'])
    threads = int(os.environ.get('DENTRO_LAYOUT_THREADS', '2'))
    if not 1 <= threads <= 8:
        raise ValueError('Invalid layout thread count')
    options.accelerator_options = AcceleratorOptions(device=device, num_threads=threads)
    try:
        converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
        converter.initialize_pipeline(InputFormat.PDF)
    except (RuntimeError, OSError) as error:
        # Optional model/runtime initialization is an I/O boundary; callers must retain evidence and try OCR.
        raise ExtractionError('Layout runtime initialization failed: '+type(error).__name__+': '+str(error)[:240]) from error
    return converter


def _move_models(converter, device):
    # Docling 2.145.0 has two enabled neural stages; keep their predictors' target device unchanged.
    # Moving weights to CPU between batches preserves initialization without reserving another consumer's VRAM.
    for pipeline in converter.initialized_pipelines.values():
        pipeline.layout_model.engine._model.to(device)
        pipeline.table_model.tf_predictor._model.to(device)


@contextmanager
def _admission(device):
    if device == 'cpu':
        yield device
        return
    from runtime.gpu_lock import GPUBusy, gpu_lease
    from runtime.inference_gateway import wait_capacity
    timeout = int(os.environ.get('DENTRO_GPU_WAIT_SECONDS', '2'))
    if not 1 <= timeout <= 600:
        raise ValueError('Invalid GPU admission wait')
    policy = os.environ.get('DENTRO_LAYOUT_BUSY_POLICY', 'cpu')
    if policy not in ('cpu', 'defer'):
        raise ValueError('Invalid busy GPU policy')
    with ExitStack() as resources:
        try:
            physical = int(os.environ['DENTRO_LAYOUT_PHYSICAL_GPU'])
            resources.enter_context(gpu_lease(os.environ['DENTRO_GPU_LOCK_DIR'], timeout=timeout, device=physical))
            # Inference holds the existing exclusive lock; extraction holds a shared lock plus
            # one physical-device lock. Never unload another worker's models under shared admission.
            wait_capacity(timeout=2, device=physical)
            import torch
            free, _ = torch.cuda.mem_get_info(int(device.split(':')[1]))
            if free < 4 * 1024 ** 3:
                raise GPUBusy('A GPU selecionada não possui 4 GiB livres para extração.')
        except GPUBusy:
            resources.close()
            if policy == 'defer':
                raise
            yield 'cpu'
        else:
            yield device


def _export_pages(document, start, end):
    exported = document.export_to_dict()
    pages = []
    for number in range(start, end + 1):
        def located(item):
            return any(proof['page_no'] == number for proof in item.get('prov', []))
        blocks = [item for item in exported['texts'] if located(item)]
        text = document.export_to_markdown(page_no=number)
        # Markdown intentionally excludes furniture. Preserve actual extracted headers
        # and footers so page numbers and official edition identifiers are not lost.
        furniture = [item['text'] for item in blocks if item.get('label') in ('page_header', 'page_footer')
                     and item.get('text') and item['text'] not in text]
        if furniture:
            text += '\n\n' + '\n'.join(furniture)
        pages.append({'page': number, 'text': text,
            'extraction_method': 'docling', 'layout': {'engine': 'docling', 'version': '2.145.0',
                'export_revision': 2,
                'page': exported['pages'][str(number)],
                'tables': [table for table in exported['tables'] if located(table)],
                'blocks': blocks}})
    return pages


def convert_pages(path, start, end):
    """Convert a bounded page range with persistent models and cooperative GPU admission."""
    if not isinstance(path, str) or type(start) is not int or type(end) is not int or not 1 <= start <= end <= start + 15:
        raise ValueError('Invalid layout batch')
    device = os.environ.get('DENTRO_LAYOUT_DEVICE', 'cpu')
    if not re.fullmatch(r'cpu|cuda:[0-9]+', device):
        raise ValueError('Invalid layout device')
    waiting = time.monotonic()
    with _conversion_lock, _admission(device) as selected:
        started = time.monotonic()
        converter = None
        try:
            converter = _converter(selected)
            if selected != 'cpu':
                _move_models(converter, selected)
            result = converter.convert(Path(path), page_range=(start, end), max_file_size=25 * 1024 * 1024)
            if result.status.value != 'success':
                raise ExtractionError('Layout conversion did not complete')
            pages = _export_pages(result.document, start, end)
            for page in pages:
                page['layout']['device'] = selected
        finally:
            if selected != 'cpu':
                import torch
                if converter is not None:
                    _move_models(converter, 'cpu')
                torch.cuda.synchronize(selected)
                with torch.cuda.device(selected):
                    torch.cuda.empty_cache()
        _logger.info('layout_batch device=%s pages=%s admission_seconds=%.3f processing_seconds=%.3f',
            selected, len(pages), started - waiting, time.monotonic() - started)
        return pages
