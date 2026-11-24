"""Extract public institutional directory columns from an official PNTP ZIP."""

from argparse import ArgumentParser
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree
from zipfile import ZipFile


COLUMNS = ('id_avaliacao', 'Poder', 'Esfera', 'Unidade Gestora', 'UF', 'Código Entidade',
           'ibge', 'Município', 'Link Site Principal')


def extract_rows(book):
    """Keep the directory fields while dropping evaluation and scoring data."""
    with ZipFile(BytesIO(book)) as archive:
        strings = [''.join(node.text or '' for node in item.findall('.//{*}t'))
                   for item in ElementTree.fromstring(archive.read('xl/sharedStrings.xml'))]
        headers = None
        with archive.open('xl/worksheets/sheet1.xml') as sheet:
            for _, row in ElementTree.iterparse(sheet):
                if not row.tag.endswith('}row'):
                    continue
                values = {}
                for cell in row:
                    value = cell.find('{*}v')
                    if value is not None:
                        key = re.match('[A-Z]+', cell.attrib['r']).group()
                        values[key] = strings[int(value.text)] if cell.get('t') == 's' else value.text
                if headers is None:
                    columns = {value: key for key, value in values.items()}
                    headers = [columns[name] for name in COLUMNS]
                else:
                    yield [values.get(key, '') for key in headers]
                row.clear()


def main():
    """Write a replayable directory capture with workbook provenance."""
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('source_url')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    url = urlsplit(args.source_url)
    if url.scheme != 'https' or url.netloc != 'cdn.atricon.org.br':
        parser.error('Provide the official Atricon download URL')
    with ZipFile(args.archive) as archive:
        books = [name for name in archive.namelist()
                 if re.fullmatch(r'pntp_\d{4}/avaliacoes_pntp_\d{4}\.xlsx', name)]
        if len(books) != 1:
            parser.error('Expected exactly one consolidated PNTP workbook')
        book = archive.read(books[0])
    data = dict(url=args.source_url, workbook_sha256=sha256(book).hexdigest(),
                columns=COLUMNS, rows=list(extract_rows(book)))
    args.output.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


if __name__ == '__main__':
    main()
