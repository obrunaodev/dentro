"""Suppress bounded publisher-marked header image draws for a comparison render."""
import io
import json
from hashlib import sha256
from math import isfinite
from pathlib import Path
import sys

from rebuild.native.dossier_glyph_asset import _check_draw_prefix

_MAX_PDF_BYTES = 8 * 1024 * 1024


def _header_properties(args):
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject

    if (len(args) != 2 or not isinstance(args[0], NameObject) or args[0] != '/Artifact' or not isinstance(args[1], DictionaryObject)):
        return False
    properties = args[1]
    attached = properties.get('/Attached')
    return (set(properties) <= {'/Type', '/Subtype', '/Attached'}
            and all(isinstance(properties.get(key), NameObject) and properties[key] == expected
                    for key, expected in (('/Type', '/Pagination'), ('/Subtype', '/Header')))
            and ('/Attached' not in properties or isinstance(attached, ArrayObject) and len(attached) == 1
                 and isinstance(attached[0], NameObject) and attached[0] == '/Top'))


def _header_draw(operations, index, source, media):
    from pypdf.generic import FloatObject, NameObject, NumberObject

    args, ops = zip(*operations[index - 5:index + 2])
    if ops not in ((b'q', b're', b'W', b'n', b'cm', b'Do', b'Q'),
                   (b'q', b're', b'W*', b'n', b'cm', b'Do', b'Q')):
        return None
    if (tuple(map(len, args)) != (0, 4, 0, 0, 6, 1, 0) or not isinstance(args[5][0], NameObject)
            or not all(isinstance(n, (NumberObject, FloatObject)) for n in (*args[1], *args[4]))):
        return None
    a, b, c, d, x, y = map(float, args[4])
    if (not all(isfinite(n) for n in (a, b, c, d, x, y)) or b or c
            or tuple(map(float, args[1])) != (x, y, a, d)
            or not (0 <= x < x + a <= media[2] and media[3] * .88 <= y < y + d <= media[3])
            or a >= media[2] / 3):
        return None
    image = source['/Resources']['/XObject'][args[5][0]].get_object()
    ref = image.indirect_reference
    subtype = image.get('/Subtype')
    if not isinstance(subtype, NameObject) or subtype != '/Image' or ref is None or '/OC' in image:
        return None
    _check_draw_prefix(operations[:index - 5])
    return {'artifact_type': 'Pagination', 'artifact_subtype': 'Header', 'object_ref': [ref.idnum, ref.generation], 'operator_index': index,
            'placement': [x, media[3] - y - d, x + a, media[3] - y]}


def _draws(source, media, operations):
    found, marks = [], []
    for index, (args, operator) in enumerate(operations):
        if operator == b'BDC':
            if args and args[0] == '/OC':
                raise ValueError('Optional content can change header visibility')
            marks.append((index, _header_properties(args)))
        elif operator == b'BMC':
            marks.append((index, False))
        elif operator == b'EMC':
            if not marks:
                raise ValueError('Page marked content is unbalanced')
            marks.pop()
        elif operator == b'Do' and len(marks) == 1 and marks[0][1] and index - 5 > marks[0][0]:
            if draw := _header_draw(operations, index, source, media):
                found.append(draw | {'marked_content_index': marks[0][0]})
        if len(marks) > 128 or len(found) > 8:
            raise ValueError('Page marked content exceeds bounds')
    if marks:
        raise ValueError('Page marked content is unbalanced or exceeds bounds')
    if len({tuple(draw['object_ref']) for draw in found}) != len(found):
        raise ValueError('Repeated header objects have ambiguous placement')
    return found


def _suppress(path, page, expected, output):
    from pypdf import PdfReader, PdfWriter, __version__

    with path.open('rb') as stream:
        raw = stream.read(_MAX_PDF_BYTES + 1)
    if not 0 < len(raw) <= _MAX_PDF_BYTES or sha256(raw).hexdigest() != expected:
        raise ValueError('Header proof requires exact bounded PDF bytes')
    source_pdf = PdfReader(io.BytesIO(raw), strict=True)
    source = source_pdf.pages[page - 1]
    media = tuple(map(float, source.mediabox))
    if (source.rotation or tuple(source.mediabox) != tuple(source.cropbox) or media[:2] != (0., 0.)
            or source.user_unit != 1 or source.get('/Annots') or '/OCProperties' in source_pdf.root_object):
        raise ValueError('Header proof requires a standard page without annotations or layers')
    operations = source.get_contents().operations
    if len(operations) > 100_000:
        raise ValueError('Header proof operator budget exceeded')
    draws = _draws(source, media, operations)
    if not draws:
        return {}
    writer = PdfWriter()
    copy = writer.add_page(source)
    contents = copy.get_contents()
    if contents.operations != operations:
        raise ValueError('Comparison copy changed the original page operators')
    suppressed = {draw['operator_index'] for draw in draws}
    contents.operations = [item for index, item in enumerate(contents.operations) if index not in suppressed]
    copy.replace_contents(contents)
    writer.write(output)
    return {'source_sha256': expected, 'source_page': page, 'pypdf_version': __version__, 'draws': draws}


if __name__ == '__main__':
    import resource

    if len(sys.argv) != 5:
        raise SystemExit('One pinned PDF page and comparison output are required')
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (_MAX_PDF_BYTES, _MAX_PDF_BYTES))
    print(json.dumps(_suppress(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], Path(sys.argv[4])),
                     allow_nan=False))
