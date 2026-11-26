"""Inspect the printed dimensions of images without extracting their pixels."""

import re
import shutil
import time

from rebuild.native.adapter import NativeExtractionError, SECONDS, _run


def _diagnostics(stderr, *, screening):
    if not stderr:
        return {}
    lines = stderr.splitlines()
    # A font weight affects text rendering. pdfimages reports it while listing image objects.
    if screening and set(lines) == {b'Syntax Warning: Invalid Font Weight'}:
        return {'invalid_font_weight': len(lines)}
    raise NativeExtractionError('Image inventory reported source warnings')


def image_inventory(document, page=None, *, deadline=None, screening_diagnostics=None):
    """Find painted image sizes on all pages without extracting image assets."""
    pages = [] if page is None else ['-f', str(page), '-l', str(page)]
    tool = shutil.which('pdfimages')
    if tool is None:
        raise NativeExtractionError('Installed pdfimages required')
    until = time.monotonic() + SECONDS
    raw, errors = _run([tool, '-list', *pages, str(document.path)],
                       min(deadline, until) if deadline is not None else until,
                       4 * 1024 * 1024)
    warnings = _diagnostics(errors, screening=screening_diagnostics is not None)
    lines = raw.decode('ascii').splitlines()
    if len(lines) < 2 or lines[0].split()[:5] != ['page', 'num', 'type', 'width', 'height']:
        raise NativeExtractionError('Malformed PDF image inventory')
    images = {}
    for line in lines[2:]:
        row = line.split()
        if len(row) != 16 or not row[0].isdigit() or not 1 <= int(row[0]) <= document.page_count:
            raise NativeExtractionError('Malformed PDF image row')
        if row[2] != 'image':
            continue
        if all(re.fullmatch(r'[0-9]+', row[i]) and int(row[i]) for i in (3, 4, 12, 13)):
            size = (72 * int(row[3]) / int(row[12]), 72 * int(row[4]) / int(row[13]))
        else:
            size = None
        images.setdefault(int(row[0]), []).append(size)
    if screening_diagnostics is not None:
        screening_diagnostics.update(warnings)
    return images


def carries_page_content(width, height, images):
    """Distinguish small printed logos from pictures large enough to contain body text."""
    return any(size is None or (size[0] >= width * .20 and size[1] >= height * .10
               and size[0] * size[1] >= width * height * .08) for size in images)
