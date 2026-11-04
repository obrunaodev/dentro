"""Read configured XLSX publications with bounded standard-library parsing."""
import io
import posixpath
import re
import zipfile
from xml.etree import ElementTree as ET

NS = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
      'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
PACKAGE = '{http://schemas.openxmlformats.org/package/2006/relationships}'

def workbook_rows(body, sheet_name=None):
    """Read a bounded XLSX sheet using standard-library XML and ZIP readers."""
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            if len(archive.infolist()) > 5000 or sum(item.file_size for item in archive.infolist()) > 15 * 1024 * 1024:
                raise ValueError('Workbook exceeds uncompressed limit')
            workbook = ET.fromstring(archive.read('xl/workbook.xml'))
            sheets = workbook.findall('.//x:sheet', NS)
            matches = [sheet for sheet in sheets if sheet_name is None or sheet.get('name') == sheet_name]
            if len(matches) != 1:
                raise ValueError('Configure one unambiguous worksheet name')
            rid = matches[0].get('{' + NS['r'] + '}id')
            relationships = ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))
            relation = next((item for item in relationships.findall(PACKAGE + 'Relationship') if item.get('Id') == rid), None)
            if relation is None or relation.get('TargetMode') == 'External':
                raise ValueError('Invalid worksheet relationship')
            target = relation.attrib['Target']
            path = posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('xl', target))
            if not path.startswith('xl/worksheets/'):
                raise ValueError('Invalid worksheet path')
            shared = ET.fromstring(archive.read('xl/sharedStrings.xml')) if 'xl/sharedStrings.xml' in archive.namelist() else None
            strings = [''.join(item.itertext()) for item in shared.findall('x:si', NS)] if shared is not None else []
            sheet, rows = ET.fromstring(archive.read(path)), []
            for row in sheet.findall('.//x:sheetData/x:row', NS):
                cells = {}
                for cell in row.findall('x:c', NS):
                    match = re.fullmatch(r'([A-Z]+)\d+', cell.get('r', ''))
                    value = cell.find('x:v', NS)
                    if not match:
                        continue
                    if cell.get('t') == 'inlineStr':
                        cells[match[1]] = ''.join(cell.find('x:is', NS).itertext())
                    elif value is not None and value.text is not None:
                        cells[match[1]] = strings[int(value.text)] if cell.get('t') == 's' else value.text
                rows.append((row.get('r', ''), cells))
            return matches[0].get('name'), rows
    except (zipfile.BadZipFile, ET.ParseError, IndexError, KeyError, TypeError) as exc:
        raise ValueError('Invalid workbook') from exc


def parse_spreadsheet(body, source, url):
    """Map configured spreadsheet headers to source-located publication observations."""
    from .protocols import _mapped_row
    config = source['config']
    sheet, rows = workbook_rows(body, config.get('sheet'))
    header_row = str(config.get('header_row', 1))
    headers = next((cells for number, cells in rows if number == header_row), None)
    if headers is None:
        raise ValueError('Spreadsheet header row was not found')
    observations = []
    for number, cells in rows:
        if int(number) <= int(header_row):
            continue
        row = {header: cells.get(column, '') for column, header in headers.items()}
        if not any(row.values()):
            continue
        result = _mapped_row(row, source, url)
        if result is not None:
            result.update(workbook_url=url, sheet=sheet, row=number)
            observations.append(result)
    metadata = {'next_url': None, 'count': len(observations)}
    if 'record_mapping' in config:
        keys = [record['record_key'] for record in observations]
        if len(set(keys)) != len(keys):
            raise ValueError('Workbook reused a native record identity')
        metadata.update(exhaustion='explicit_end', raw_rows=len(rows) - int(header_row),
                        unresolved_rows=sum(record['record_type'] == 'unresolved' for record in observations))
    return observations, metadata
