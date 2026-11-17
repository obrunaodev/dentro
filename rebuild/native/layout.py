"""Offline CPU layout candidates; conversion status never accepts rows or facts."""
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
import time

from rebuild.native.adapter import MAX_PDF_BYTES, MAX_PAGES, NativeExtractionError, inspect_document, _run

MAX_JSON = 16 * 1024 * 1024
CONFIGURATION = {'policy_version': 1, 'device': 'cpu', 'threads': 1, 'ocr': False,
                 'table_structure': True, 'document_timeout_seconds': 120}


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def _manifest(root, manifest):
    if not isinstance(root, Path) or not root.is_dir() or not isinstance(manifest, list) or not 1 <= len(manifest) <= 16:
        raise NativeExtractionError('Existing offline models and bounded manifest required')
    root, records, total = root.resolve(), {}, 0
    for record in manifest:
        if not isinstance(record, dict) or set(record) != {'path', 'sha256', 'bytes'}:
            raise NativeExtractionError('Exact model manifest fields required')
        name, size, checksum = (record[key] for key in ('path', 'bytes', 'sha256'))
        if (not isinstance(name, str) or not name or '\\' in name or PurePosixPath(name).is_absolute()
                or '..' in PurePosixPath(name).parts or PurePosixPath(name).as_posix() != name or name in records
                or type(size) is not int or size < 1 or not isinstance(checksum, str) or not re.fullmatch('[a-f0-9]{64}', checksum)):
            raise NativeExtractionError('Invalid model manifest identity or bounds')
        total += size
        path = root / name
        if total > 1024 * 1024 * 1024 or path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file() or path.stat().st_size != size:
            raise NativeExtractionError('Offline model artifact missing or outside manifest bounds')
        actual = hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                actual.update(chunk)
        if actual.hexdigest() != checksum:
            raise NativeExtractionError('Offline model digest mismatch')
        records[name] = dict(record)
    # Snapshot documentation and HF cache indexes are not model inputs; every
    # weight/config artifact remains bound to the supplied immutable manifest.
    actual_files = {path.relative_to(root).as_posix() for path in root.rglob('*')
                    if path.is_file() and '.cache' not in path.relative_to(root).parts
                    and path.suffix in ('.json', '.safetensors', '.onnx', '.bin', '.pt', '.pth')}
    if actual_files != set(records):
        raise NativeExtractionError('Runtime model files must exactly match the manifest')
    return [records[name] for name in sorted(records)]


def _remap(value, page, depth=0):
    if depth > 80:
        raise NativeExtractionError('Layout structure nesting limit exceeded')
    if isinstance(value, list):
        return [_remap(item, page, depth + 1) for item in value]
    if isinstance(value, dict):
        if 'page_no' in value and (type(value['page_no']) is not int or value['page_no'] != 1):
            raise NativeExtractionError('Layout provenance escaped the isolated page')
        return {key: page if key == 'page_no' else _remap(item, page, depth + 1) for key, item in value.items()}
    return value


def _structures(export, page):
    if not isinstance(export, dict) or set(export) != {'blocks', 'tables', 'body', 'groups', 'page'}:
        raise NativeExtractionError('Exact structured layout fields required')
    blocks, tables = export['blocks'], export['tables']
    if not isinstance(blocks, list) or not isinstance(tables, list) or len(blocks) > 10000 or len(tables) > 1000:
        raise NativeExtractionError('Layout block or table limit exceeded')
    cells = 0
    for table in tables:
        data = table['data']
        rows, columns, entries = (data[key] for key in ('num_rows', 'num_cols', 'table_cells'))
        if (type(rows) is not int or type(columns) is not int or not 0 <= rows <= 10000 or not 0 <= columns <= 1000
                or rows * columns > 100000 or not isinstance(entries, list)):
            raise NativeExtractionError('Layout table dimensions outside bounds')
        cells += len(entries)
    if cells > 100000:
        raise NativeExtractionError('Layout cell limit exceeded')
    return _remap(export, page)


def _candidate(metadata, page, derived_hash, manifest, converted, crop):
    if not isinstance(converted, dict) or set(converted) != {'status', 'docling_version', 'docling_core_version', 'structures'}:
        raise NativeExtractionError('Unexpected layout converter output')
    structures = _structures(converted['structures'], page)
    issues = []
    if converted['status'] != 'success':
        issues.append({'code': 'layout_conversion_incomplete'})
    if crop is not None:
        size = structures['page']['size']
        if not 0 <= crop[0] < crop[2] <= size['width'] or not 0 <= crop[1] < crop[3] <= size['height']:
            raise NativeExtractionError('Layout crop must lie inside the original page')
        issues.append({'code': 'layout_crop_unresolved_full_page_context'})
    candidate = {'format_version': 1, 'document_sha256': metadata['document_sha256'], 'page': page,
                 'page_count': metadata['page_count'], 'derived_page_sha256': derived_hash, 'page_map': {'1': page},
                 'models_manifest_sha256': hashlib.sha256(_canonical(manifest)).hexdigest(), 'model_artifacts': manifest,
                 'configuration': dict(CONFIGURATION), 'method': {'name': 'docling-layout', 'version': converted['docling_version']},
                 'docling_core_version': converted['docling_core_version'], 'conversion_status': converted['status'],
                 'context': {'scope': 'full_original_page', 'requested_crop': list(crop) if crop is not None else None},
                 'structures': structures, 'issues': issues, 'state': 'unresolved' if issues else 'layout_candidate'}
    if len(_canonical(candidate)) > MAX_JSON:
        raise NativeExtractionError('Layout candidate JSON limit exceeded')
    return candidate


def layout_page(raw_pdf, one_based_page, *, models_root, models_manifest, crop=None):
    """Convert one original page to unaccepted offline layout/table candidates."""
    if not isinstance(raw_pdf, bytes) or not 0 < len(raw_pdf) <= MAX_PDF_BYTES:
        raise NativeExtractionError('Bounded PDF bytes required')
    if type(one_based_page) is not int or not 1 <= one_based_page <= MAX_PAGES:
        raise NativeExtractionError('Bounded one-based page required')
    if crop is not None and (not isinstance(crop, tuple) or len(crop) != 4
                            or any(type(value) not in (int, float) or not math.isfinite(value) for value in crop)):
        raise NativeExtractionError('Four finite layout crop coordinates required')
    deadline = time.monotonic() + 150
    metadata = inspect_document(raw_pdf)
    if one_based_page > metadata['page_count']:
        raise NativeExtractionError('Requested page exceeds document page count')
    manifest = _manifest(models_root, models_manifest)
    from pypdf import PdfReader, PdfWriter
    with tempfile.TemporaryDirectory(prefix='dentro-layout-') as folder:
        source = Path(folder) / 'source.pdf'
        source.write_bytes(raw_pdf)
        reader, writer = PdfReader(source), PdfWriter()
        writer.add_page(reader.pages[one_based_page - 1])
        isolated = Path(folder) / 'one-page.pdf'
        writer.write(isolated)
        derived = hashlib.sha256(isolated.read_bytes()).hexdigest()
        bootstrap = 'import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module("rebuild.native.layout",run_name="__main__")'
        output, _ = _run([sys.executable, '-B', '-c', bootstrap, str(Path(__file__).resolve().parents[2]),
                          '--worker', str(isolated), str(models_root.resolve())], deadline, MAX_JSON)
    try:
        converted = json.loads(output, parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonfinite layout JSON')))
    except (UnicodeError, ValueError) as error:
        raise NativeExtractionError('Invalid layout converter JSON') from error
    return _candidate(metadata, one_based_page, derived, manifest, converted, crop)


def _worker(path, models):
    # Set process-local offline/CPU controls before importing the model runtime;
    # the caller additionally owns the container's network and memory limits.
    # Docling resolves Path.home() during import, even for an unmapped container UID.
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', CUDA_VISIBLE_DEVICES='',
                      HOME=str(Path(path).parent), HF_HOME='/tmp/dentro-layout-hf', OMP_NUM_THREADS='1')
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, AcceleratorOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    options = PdfPipelineOptions(artifacts_path=Path(models), do_table_structure=True, do_ocr=False, document_timeout=120)
    options.accelerator_options = AcceleratorOptions(device='cpu', num_threads=1)
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    result = converter.convert(Path(path), max_file_size=MAX_PDF_BYTES)
    export = result.document.export_to_dict()
    tables = [{key: value for key, value in table.items() if key != 'image'} for table in export['tables']]
    page = {key: value for key, value in export['pages']['1'].items() if key != 'image'}
    output = {'status': result.status.value, 'docling_version': importlib.metadata.version('docling'),
              'docling_core_version': importlib.metadata.version('docling-core'),
              'structures': {'blocks': export['texts'], 'tables': tables, 'body': export['body'],
                             'groups': export['groups'], 'page': page}}
    raw = _canonical(output)
    if len(raw) > MAX_JSON:
        raise NativeExtractionError('Layout converter JSON limit exceeded')
    sys.stdout.buffer.write(raw)


if __name__ == '__main__':
    if len(sys.argv) != 4 or sys.argv[1] != '--worker':
        raise NativeExtractionError('Internal layout worker invocation required')
    _worker(sys.argv[2], sys.argv[3])
