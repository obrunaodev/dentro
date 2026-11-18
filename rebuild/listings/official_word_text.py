"""Read bounded paragraphs from the main body of an official Word document."""
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from rebuild.listings.range_http import MIB, SourceFailure


def paragraphs(raw):
    """Extract the main DOCX story without opening embedded files or external relationships."""
    if type(raw) is not bytes or not 0 < len(raw) <= 3 * MIB:
        raise SourceFailure('official_word_document_size')
    try:
        with ZipFile(BytesIO(raw)) as archive:
            entries = [info for info in archive.infolist() if info.filename == 'word/document.xml']
            if len(entries) != 1 or not 0 < entries[0].file_size <= 2 * MIB or entries[0].flag_bits & 1:
                raise SourceFailure('official_word_body_unverified')
            with archive.open(entries[0]) as body:
                xml = body.read(2 * MIB + 1)
        if len(xml) != entries[0].file_size or b'\x00' in xml or b'<!' in xml:
            raise SourceFailure('official_word_body_unverified')
        document = ET.fromstring(xml)
    except (BadZipFile, ET.ParseError, NotImplementedError, EOFError) as error:
        raise SourceFailure('official_word_body_unverified') from error
    ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    if document.tag != ns + 'document' or document.find(ns + 'body') is None:
        raise SourceFailure('official_word_body_unverified')
    return '\n'.join(''.join(node.text or '' for node in para.iter(ns + 't'))
                     for para in document.find(ns + 'body').iter(ns + 'p'))
