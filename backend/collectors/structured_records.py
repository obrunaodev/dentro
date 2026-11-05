"""Preserve row identities and evidence in declarative JSON and workbook readers."""
import hashlib
import json

from .listing_records import KINDS, _published_date


def validate_record_mapping(adapter, config):
    """Validate nonexecutable structured record and terminal-field mappings."""
    if adapter not in ('json', 'spreadsheet') or not isinstance(config, dict):
        raise ValueError('Typed structured records require JSON or spreadsheet readers')
    if set(config) - {'id_path', 'kind', 'end_path', 'empty_path'} or config.get('kind', 'unresolved') not in KINDS:
        raise ValueError('Invalid structured record mapping')
    for name in ('id_path', 'end_path', 'empty_path'):
        if name in config and (not isinstance(config[name], str) or not 1 <= len(config[name]) <= 500):
            raise ValueError('Invalid structured record path')
    if adapter == 'spreadsheet' and any(name in config for name in ('end_path', 'empty_path')):
        raise ValueError('Workbooks use their verified worksheet boundary')


def typed_row(row, result, source, listing_url):
    """Attach native identity and literal field evidence without merging equal target URLs."""
    from .protocols import field_at
    config = source['config']['record_mapping']
    native = field_at(row, config['id_path'], required=True) if 'id_path' in config else None
    if native is not None and (isinstance(native, bool) or not isinstance(native, (str, int)) or not str(native).strip()):
        raise ValueError('Invalid structured native record identity')
    evidence = {name: {'path': path, 'literal': field_at(row, path)}
                for name, path in source['config']['fields'].items()}
    locator = {'native_id': str(native)} if native is not None else {
        name: result.get(name) for name in ('url', 'title', 'institution', 'published_at', 'contest_metadata')}
    key = hashlib.sha256(json.dumps(locator, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    links = [{'url': result['url'], 'label': result['title']}]
    if result.get('document_url') is not None:
        links.append({'url': result['document_url'], 'label': 'Documento vinculado pela linha oficial'})
    return {**result, 'record_key': key, 'record_type': config.get('kind', 'unresolved'),
            'record_locator': locator, 'field_evidence': evidence, 'source_record_url': listing_url,
            'published_at': _published_date(result['published_at']),
            'original_published_at': _published_date(result.get('original_published_at')),
            'authority_claim': {key: result[key] for key in ('institution_id', 'jurisdiction', 'branch', 'state', 'municipality_id', 'publisher_role')
                                if key in result and result[key] is not None},
            'observed_links': links}


def unreadable_directory_row(row, source, listing_url, index, error):
    """Retain one failed directory row as evidence without turning the listing URL into a publisher."""
    from .protocols import field_at
    config = source['config']
    mapping = config['record_mapping']
    native = field_at(row, mapping['id_path']) if 'id_path' in mapping else None
    native = str(native) if type(native) in (str, int) and str(native).strip() and len(str(native)) <= 240 else None
    digest = hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()
    locator = {'native_id': native} if native is not None else {'row': index, 'row_sha256': digest, 'listing_url': listing_url}
    title = field_at(row, config['fields']['title'])
    title = title.strip()[:160] if isinstance(title, str) and title.strip() else 'Registro de diretório · linha ' + str(index + 1)
    return {'record_key': hashlib.sha256(json.dumps(locator, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
        'record_type': 'unresolved', 'record_locator': locator, 'title': title, 'url': listing_url,
        'institution': None, 'published_at': None, 'original_published_at': None, 'excerpt': '', 'page': None,
        'observed_links': [], 'authority_claim': {}, 'contest_metadata': {}, 'source_record_url': listing_url,
        'reader_issues': [{'code': 'directory_row_unreadable', 'detail': str(error)[:500]}],
        'field_evidence': {'row': {'index': index, 'sha256': digest}}}


def structured_exhaustion(payload, rows, records, source, total, next_url):
    """Require explicit end fields or count reconciliation rather than a short or missing page."""
    from .protocols import field_at
    config = source['config']['record_mapping']
    signals = {name: field_at(payload, config[name], required=True)
               for name in ('end_path', 'empty_path') if name in config}
    if any(type(value) is not bool for value in signals.values()):
        raise ValueError('Structured terminal evidence must be boolean')
    terminal = signals.get('end_path', False) or signals.get('empty_path', False)
    if terminal and next_url or signals.get('empty_path', False) and rows:
        raise ValueError('Structured terminal evidence contradicts its records or continuation')
    if not rows and not terminal and total != 0:
        raise ValueError('Empty array without terminal proof is not a verified empty listing')
    unique = {}
    for record in records:
        key = record['record_key']
        if key in unique and unique[key] != record:
            raise ValueError('Publisher reused a record identity with conflicting contents')
        unique[key] = record
    return list(unique.values()), {'exhaustion': 'explicit_end' if terminal or total == 0 else 'unknown',
        'raw_rows': len(rows), 'unresolved_rows': sum(record['record_type'] == 'unresolved' for record in unique.values()),
        'excluded_rows': len(rows) - len(records)}
