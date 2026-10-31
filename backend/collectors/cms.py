"""Extract bounded CMS encapsulated PDF content without claiming signature validation."""

SIGNED_DATA = bytes.fromhex('2a864886f70d010702')
DATA = bytes.fromhex('2a864886f70d010701')
LIMIT = 25 * 1024 * 1024


def _element(body, position, depth=0):
    if depth > 16 or position + 2 > len(body):
        raise ValueError('Invalid CMS nesting or truncated element')
    tag, length = body[position], body[position + 1]
    if tag & 31 == 31:
        raise ValueError('Unsupported CMS tag')
    start = position + 2
    if length == 128:
        if not tag & 32:
            raise ValueError('Primitive CMS element has indefinite length')
        end = start
        while body[end:end + 2] != b'\x00\x00':
            _, _, _, end = _element(body, end, depth + 1)
        return tag, start, end, end + 2
    if length & 128:
        count = length & 127
        if count > 4 or start + count > len(body):
            raise ValueError('Invalid CMS length')
        length = int.from_bytes(body[start:start + count], 'big')
        start += count
    end = start + length
    if end > len(body):
        raise ValueError('Truncated CMS content')
    return tag, start, end, end


def _children(body, element):
    position, end = element[1], element[2]
    children = []
    while position < end:
        item = _element(body, position)
        if item[3] > end:
            raise ValueError('CMS child exceeds its container')
        children.append(item)
        position = item[3]
    return children


def encapsulated_pdf(body):
    """Return a PDF carried by CMS SignedData, retaining no assertion about its signature."""
    if not isinstance(body, bytes) or len(body) > LIMIT:
        raise ValueError('Invalid signed journal size')
    if body.startswith(b'%PDF-'):
        return body, 'pdf'
    outer = _element(body, 0)
    info = _children(body, outer)
    if outer[0] != 48 or outer[3] != len(body) or len(info) != 2 or body[info[0][1]:info[0][2]] != SIGNED_DATA or info[1][0] != 160:
        raise ValueError('Expected CMS SignedData')
    signed = _children(body, info[1])
    if len(signed) != 1 or signed[0][0] != 48:
        raise ValueError('Invalid CMS SignedData container')
    signed_fields = _children(body, signed[0])
    if len(signed_fields) < 4 or signed_fields[2][0] != 48:
        raise ValueError('Invalid CMS signed fields')
    content = _children(body, signed_fields[2])
    if len(content) != 2 or body[content[0][1]:content[0][2]] != DATA or content[1][0] != 160:
        raise ValueError('CMS does not encapsulate data')
    octets = _children(body, content[1])
    if len(octets) != 1 or octets[0][0] != 4:
        raise ValueError('Unsupported CMS content encoding')
    pdf = body[octets[0][1]:octets[0][2]]
    if not pdf.startswith(b'%PDF-'):
        raise ValueError('CMS content is not a PDF')
    return pdf, 'cms_signed_data_signature_unverified'
