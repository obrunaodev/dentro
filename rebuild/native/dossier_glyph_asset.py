"""Read a bounded opaque image drawn last, at its original PDF placement."""
import base64
from hashlib import sha256
import io
import json
from math import isfinite
from pathlib import Path
import sys
import time
import zlib

from PIL import Image

_MAX_PIXELS = 1024 ** 2
_MAX_RESULT_BYTES = _MAX_PIXELS * 4 + 5000
_MAX_PDF_BYTES = 8 * 1024 * 1024
_PATH_CONSTRUCTION = {b'm', b'l', b'c', b'v', b'y', b'h', b're'}
_PATH_END = {b'S', b's', b'f', b'F', b'f*', b'B', b'B*', b'b', b'b*', b'n'}
_CLIPPING = {b'W', b'W*'}


def read_glyph_asset(document, page, *, deadline):
    """Return original RGB bytes, proven placement, and source identity."""
    from rebuild.native.adapter import _run

    raw, _ = _run([sys.executable, __file__, str(document.path), str(page), document.document_sha256],
                  min(time.monotonic() + 12, deadline), _MAX_RESULT_BYTES, serial_omp=True)
    result = json.loads(raw)
    pixels = base64.b64decode(result.pop('pixels'), validate=True)
    width, height = result['size']
    if (result['document_sha256'] != document.document_sha256 or result['page'] != page
            or not 0 < width * height <= _MAX_PIXELS or len(pixels) != width * height * 3
            or sha256(pixels).hexdigest() != result['rgb_sha256']):
        raise ValueError('Embedded image bytes do not match their source and placement')
    return Image.frombytes('RGB', (width, height), pixels), result


def _check_draw_prefix(operations):
    depth = 0
    path_open = clip_pending = text_open = False
    for args, operator in operations:
        if depth == 0 and (operator in (b'cm', b'gs') or operator in _CLIPPING):
            raise ValueError('Image inherits an unresolved drawing state')
        if clip_pending and operator not in _PATH_END:
            raise ValueError('Unfinished clipping path before final image draw')
        # The current path survives q/Q and can contribute subpaths to the final clip.
        if operator in _PATH_CONSTRUCTION:
            path_open = True
        elif operator in _PATH_END:
            path_open = clip_pending = False
        elif operator in _CLIPPING:
            if not path_open:
                raise ValueError('Clipping path has no current path')
            clip_pending = True
        if operator == b'q':
            depth += 1
        elif operator == b'Q':
            depth -= 1
        if not 0 <= depth <= 128:
            raise ValueError('Unbalanced graphics context')
        if operator in (b'BT', b'ET'):
            if text_open == (operator == b'BT'):
                raise ValueError('Unbalanced text object before final image draw')
            text_open = operator == b'BT'
        if operator == b'Tr' and (len(args) != 1 or not isinstance(args[0], int) or not 0 <= args[0] <= 3):
            raise ValueError('Unsupported text rendering mode before final image draw')
    if depth:
        raise ValueError('Image inherits a graphics context')
    if path_open:
        raise ValueError('Image inherits an unfinished path')
    if text_open:
        raise ValueError('Unbalanced text object before final image draw')


def _final_draw(operations):
    tail = len(operations)
    while tail and operations[tail - 1][1] == b'EMC':
        tail -= 1
    opened = tail - 7
    if opened < 0:
        raise ValueError('Final image draw is unavailable')
    args, operators = zip(*operations[opened:tail])
    if operators not in ((b'q', b're', b'W', b'n', b'cm', b'Do', b'Q'),
                         (b'q', b're', b'W*', b'n', b'cm', b'Do', b'Q')):
        raise ValueError('Image must be the final draw inside its own rectangular clip')
    _check_draw_prefix(operations[:opened])
    if any(operator == b'BDC' and args[0] == '/OC' for args, operator in operations):
        raise ValueError('Image is on a page with optional drawing layers')
    rectangle, matrix = tuple(map(float, args[1])), tuple(map(float, args[4]))
    a, b, c, d, x, y = matrix
    if not all(isfinite(n) for n in (*matrix, *rectangle)) or b or c or not min(a, d) > 0:
        raise ValueError('Image draw must be axis aligned')
    if rectangle != (x, y, a, d):
        raise ValueError('Rectangular clip differs from the exact image placement')
    return matrix, args[5][0]


def _decode_pixels(image):
    from pypdf.generic import BooleanObject

    width, height = (int(image[key]) for key in ('/Width', '/Height'))
    if (not 0 < width * height <= _MAX_PIXELS or min(width, height) < 3
            or image.get('/Subtype') != '/Image' or image.get('/ColorSpace') != '/DeviceRGB'
            or image.get('/BitsPerComponent') != 8 or image.get('/Filter') != '/FlateDecode'
            or any(key in image for key in ('/Mask', '/SMask', '/Decode', '/DecodeParms', '/OC', '/ImageMask'))):
        raise ValueError('Unsupported opaque embedded RGB image')
    interp = image.get('/Interpolate', BooleanObject(False))
    if not isinstance(interp, BooleanObject) or interp.value:
        raise ValueError('Interpolated embedded image is unsupported')
    # Decode only the byte count declared by the already bounded RGB dimensions.
    decoder = zlib.decompressobj()
    pixels = decoder.decompress(image._data, width * height * 3 + 1)
    if len(pixels) != width * height * 3 or not decoder.eof or decoder.unused_data:
        raise ValueError('Embedded pixel stream does not match its declared geometry')
    return width, height, pixels


def _read(path, page, expected):
    from pypdf import PdfReader, __version__

    with path.open('rb') as stream:
        pdf = stream.read(_MAX_PDF_BYTES + 1)
    if not 0 < len(pdf) <= _MAX_PDF_BYTES or sha256(pdf).hexdigest() != expected:
        raise ValueError('Glyph PDF differs from the exact bounded staged source')
    reader = PdfReader(io.BytesIO(pdf), strict=True)
    if '/OCProperties' in reader.root_object:
        raise ValueError('Optional content configuration is unsupported')
    source = reader.pages[page - 1]
    media, crop = tuple(map(float, source.mediabox)), tuple(map(float, source.cropbox))
    if (source.rotation or media != crop or media[:2] != (0., 0.) or source.get('/Annots')
            or source.user_unit != 1):
        raise ValueError('Nonstandard glyph page geometry')
    if '/Group' in source and dict(source['/Group']) != {'/Type': '/Group', '/S': '/Transparency',
                                                        '/CS': '/DeviceRGB'}:
        raise ValueError('Nonstandard page transparency group')
    operations = source.get_contents().operations
    if len(operations) > 100_000:
        raise ValueError('Glyph page content exceeds operator bounds')
    matrix, name = _final_draw(operations)
    a, _, _, d, x, y = matrix
    if not 0 <= x < x + a <= media[2] or not 0 <= y < y + d <= media[3]:
        raise ValueError('Image lies outside the page')
    image = source['/Resources']['/XObject'][name].get_object()
    width, height, pixels = _decode_pixels(image)
    ref = image.indirect_reference
    return {'page': page, 'document_sha256': expected, 'object_ref': [ref.idnum, ref.generation],
            'placement': [x, media[3] - y - d, x + a, media[3] - y], 'matrix': matrix,
            'size': [width, height], 'pypdf_version': __version__, 'page_transparency_group': '/Group' in source,
            'rgb_sha256': sha256(pixels).hexdigest(), 'pixels': base64.b64encode(pixels).decode('ascii')}


if __name__ == '__main__':
    import resource

    if len(sys.argv) != 4:
        raise SystemExit('One pinned PDF page is required')
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    print(json.dumps(_read(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]), allow_nan=False))
