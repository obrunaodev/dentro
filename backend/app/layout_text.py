"""Extract small CPU-only Docling batches with persistent page-level layout evidence."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

from pypdf import PdfReader

from .pdf_text import ExtractionError, _bounded_output


def extract_layout_pdf(path):
    """Resume two-page layout batches without loading Docling in the API or crawler process."""
    if not isinstance(path, str) or not path:
        raise ValueError('Invalid layout PDF path')
    source = Path(path)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    total = len(PdfReader(path).pages)
    root = Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'layout-cache' / (digest + '-v1')
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    missing = [page for page in range(1, total + 1) if not (root / f'{page}.json.gz').exists()]
    if missing:
        start, end = missing[0], min(total, missing[0] + 1)
        raw = _bounded_output([sys.executable, '-m', 'app.layout_text', path, str(start), str(end)], timeout=240)
        result = json.loads(raw)
        if not isinstance(result, list) or {page.get('page') for page in result} != set(range(start, end + 1)):
            raise ExtractionError('Layout engine returned invalid page boundaries')
        for page in result:
            if not isinstance(page.get('text'), str) or not isinstance(page.get('layout'), dict):
                raise ExtractionError('Layout engine returned invalid text evidence')
            fd, temporary = tempfile.mkstemp(dir=root)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(gzip.compress(json.dumps(page, ensure_ascii=False).encode()))
                os.replace(temporary, root / f"{page['page']}.json.gz")
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
    pages = []
    for number in range(1, total + 1):
        cache = root / f'{number}.json.gz'
        if cache.exists():
            with gzip.open(cache, 'rb') as stream:
                raw = stream.read(10 * 1024 * 1024 + 1)
            if len(raw) > 10 * 1024 * 1024:
                raise ExtractionError('Layout page cache exceeded its size limit')
            page = json.loads(raw)
            if page.get('page') != number or not isinstance(page.get('text'), str):
                raise ExtractionError('Invalid cached layout page')
            pages.append(page)
    return ('extracted' if len(pages) == total else 'extracted_partial'), pages


def convert_pages(path, start, end):
    """Run the optional Docling dependency only inside the dedicated CPU image."""
    if not isinstance(path, str) or type(start) is not int or type(end) is not int or not 1 <= start <= end <= start + 1:
        raise ValueError('Invalid layout batch')
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (PdfPipelineOptions, TesseractCliOcrOptions,
                                                   AcceleratorOptions, AcceleratorDevice)
    from docling.document_converter import DocumentConverter, PdfFormatOption
    options = PdfPipelineOptions(artifacts_path=Path(os.environ['DOCLING_ARTIFACTS_PATH']),
                                 do_table_structure=True, do_ocr=True, document_timeout=180)
    options.ocr_options = TesseractCliOcrOptions(lang=['por', 'eng'])
    options.accelerator_options = AcceleratorOptions(device=AcceleratorDevice.CPU, num_threads=2)
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    result = converter.convert(Path(path), page_range=(start, end), max_file_size=25 * 1024 * 1024)
    if result.status.value != 'success':
        raise ExtractionError('Layout conversion did not complete')
    document = result.document
    exported = document.export_to_dict()
    pages = []
    for number in range(start, end + 1):
        located = lambda item: any(proof['page_no'] == number for proof in item.get('prov', []))
        pages.append({'page': number, 'text': document.export_to_markdown(page_no=number),
                      'extraction_method': 'docling', 'layout': {
                          'engine': 'docling', 'version': '2.145.0',
                          'page': exported['pages'][str(number)],
                          'tables': [table for table in exported['tables'] if located(table)],
                          'blocks': [item for item in exported['texts'] if located(item)]}})
    return pages


if __name__ == '__main__':
    print(json.dumps(convert_pages(sys.argv[1], int(sys.argv[2]), int(sys.argv[3])), ensure_ascii=False))
