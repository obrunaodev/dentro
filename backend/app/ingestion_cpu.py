"""Stream finite CPU-only page stages inside the independent execution supervisor."""
import json
import os
import sys
from contextlib import redirect_stdout


def extract_pages(path, stage, first, count):
    """Run only a validated native, layout or OCR batch without GPU/model-agent admission."""
    if (not isinstance(path, str) or not path or stage not in ('preview', 'native', 'layout', 'ocr')
            or type(first) is not int or first < 1 or type(count) is not int or count < 1
            or count > (1 if stage == 'preview' else 8 if stage == 'native' else 2)
            or stage == 'preview' and first != 1):
        raise ValueError('Invalid CPU extraction page range')
    # Enforce this before optional runtimes import; inherited GPU settings cannot override a CPU turn.
    os.environ['CUDA_VISIBLE_DEVICES'] = ''
    os.environ['DENTRO_LAYOUT_DEVICE'] = 'cpu'
    os.environ['DENTRO_AGENT_ENABLED'] = '0'
    from .ingestion_pdf import _extract
    if stage in ('preview', 'native'):
        _extract(path, first, count)
        return
    from pypdf import PdfReader
    from .document_stages import layout_batch, ocr_stage
    total = len(PdfReader(path).pages)
    if first > total:
        raise ValueError('CPU extraction starts beyond the physical PDF')
    _emit({'total_pages': total, 'first_page': first})
    end = min(total, first + count - 1)
    if stage == 'layout':
        with redirect_stdout(sys.stderr):
            pages = layout_batch(path, first, end)
        for page in pages:
            _emit(page)
    else:
        for number in range(first, end + 1):
            with redirect_stdout(sys.stderr):
                page = ocr_stage(path, number)
            _emit(page)


def _emit(packet):
    print(json.dumps(packet, ensure_ascii=False, allow_nan=False), flush=True)


if __name__ == '__main__':
    extract_pages(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
