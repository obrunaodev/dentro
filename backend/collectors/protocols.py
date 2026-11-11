"""Interpret declarative public listing protocols without publisher-specific routes."""

import json
import re
import string
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit, parse_qsl

from .banks import normalized, public_url
from .source_config import validate_config
from .spreadsheet import workbook_rows, parse_spreadsheet






def field_at(value, path, required=False):
    """Read a dotted object/array path without executing expressions."""
    current = value
    for part in path.split('.') if path else []:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            if required:
                raise ValueError('Configured data path was not found: ' + path)
            return None
    return current


def render(value, context):
    """Substitute scalar template fields while rejecting attribute/index expression evaluation."""
    if isinstance(value, dict):
        return {key: render(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [render(item, context) for item in value]
    if not isinstance(value, str):
        return value
    for _, key, specification, conversion in string.Formatter().parse(value):
        if key is not None and (not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', key) or specification or conversion or key not in context):
            raise ValueError('Unknown or unsafe template field')
    return value.format_map(context)


def permitted_listing(source, url):
    """Keep configured listing requests within their explicit source origins."""
    parsed = urlsplit(url)
    path = '/' if parsed.path == '' else parsed.path
    from .namespaces import path_in_namespace, query_in_namespace
    return (public_url(url) and parsed.hostname in source['allowed_hosts']
            and path_in_namespace(path, source['path_prefix'])
            and query_in_namespace(parsed.query, source['config'].get('namespace_query', {})))


def permitted_record_target(source, url, kind):
    """Retain exact linked files without authorizing traversal of their storage origin."""
    if permitted_listing(source, url):
        return True
    from .authority import source_host
    from .text_links import public_content_url
    if not public_url(url) or source_host(url) is None or public_content_url(url) is None:
        return False
    if source['config'].get('authority_directory'):
        return True
    hosts = {host.removeprefix('www.') for host in source['allowed_hosts']}
    return kind in ('publication', 'attachment') and urlsplit(url).hostname.removeprefix('www.') not in hosts


def request_for(source, cursor):
    """Build a public request entirely from the source definition and frozen search cursor."""
    config = source['config']
    request = config.get('request', {})
    context = {**cursor, 'search_terms': config.get('search_joiner', ' ').join(source.get('research_context', {}).get('search_terms', []))}
    context['acquisition_terms'] = config.get('search_joiner', ' ').join(config.get('acquisition_terms', []))
    if config.get('date_partition')=='month':
        from .date_partitions import month_request_context
        context.update(month_request_context(cursor))
    for key in ('from_date', 'to_date', 'publication_date','publication_month','partition_from_date','partition_to_date'):
        if key in context:
            parsed_date = date.fromisoformat(context[key])
            context[key + '_br'] = parsed_date.strftime('%d/%m/%Y')
            context[key + '_dmy'] = parsed_date.strftime('%d-%m-%Y')
    url = render(request.get('url', source['url']), context)
    query = render(request.get('query', {}), context)
    pagination = config.get('pagination', {})
    if 'parameter' in pagination:
        query[pagination['parameter']] = cursor['page']
    if 'page_size_parameter' in pagination:
        query[pagination['page_size_parameter']] = pagination['page_size']
    if 'previous_page_parameter' in pagination and cursor.get('cursor_values'):
        query[pagination['previous_page_parameter']] = cursor['page'] - pagination.get('step', 1)
    query.update(cursor.get('cursor_values', {}))
    if cursor.get('next_url'):
        url, query = cursor['next_url'], {}
    parsed = urlsplit(url)
    query = [(key,value) for key,value in parse_qsl(parsed.query,keep_blank_values=True) if key not in query] + list(query.items())
    url = urlunsplit(parsed._replace(query=urlencode(query, doseq=True)))
    if not permitted_listing(source, url):
        raise ValueError('Listing URL is outside configured source origins')
    method = request.get('method', 'GET')
    data = json.dumps(render(request.get('body', {}), context), ensure_ascii=False).encode() if method == 'POST' else None
    return url, data, {'Content-Type': 'application/json'} if data is not None else {}


class Links(HTMLParser):
    def __init__(self, script_id=None, scope_tag=None, scope_class=None):
        super().__init__(convert_charrefs=True)
        self.current, self.parts, self.links = None, [], []
        self.script_id, self.in_script, self.script = script_id, False, []
        self.refresh_url = None
        self.scope_tag = scope_tag if scope_tag is not None else 'div' if scope_class is not None else None
        self.scope_class, self.scope_depth, self.scope_found = scope_class, 0, False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.scope_tag:
            matches = self.scope_class is None or self.scope_class in attrs.get('class', '').split()
            if tag == self.scope_tag and (self.scope_depth or matches):
                self.scope_depth += 1
                self.scope_found = True
            if not self.scope_depth:
                return
        if tag == 'meta' and attrs.get('http-equiv', '').lower() == 'refresh':
            target = re.search(r'(?:^|;)\s*url\s*=\s*[\"\']?([^\"\']+)', attrs.get('content', ''), re.I)
            if target:
                self.refresh_url = target[1].strip()
        if tag == 'a' and attrs.get('href'):
            self.current, self.parts = attrs, []
        if tag == 'script' and self.script_id and attrs.get('id') == self.script_id:
            self.in_script = True

    def handle_data(self, data):
        if self.scope_tag and not self.scope_depth:
            return
        if self.current is not None:
            self.parts.append(data)
        if self.in_script:
            self.script.append(data)

    def handle_endtag(self, tag):
        if self.scope_tag and not self.scope_depth:
            return
        if tag == 'a' and self.current is not None:
            self.links.append((self.current['href'], ' '.join(''.join(self.parts).split()), self.current))
            self.current = None
        if tag == 'script':
            self.in_script = False
        if tag == self.scope_tag:
            self.scope_depth -= 1


def parse_html(body, source, url):
    """Extract configured relevant public links and explicitly observed continuation links."""
    config = source['config']
    if 'record_reader' in config:
        from .listing_records import parse_record_listing
        from .html_encoding import decoding_identity
        records, metadata = parse_record_listing(body, source, url)
        for record in records:
            record['html_decoding'] = decoding_identity(body)
        return records, metadata
    parser = Links(scope_tag=config.get('listing_tag'), scope_class=config.get('listing_class'))
    from .html_encoding import strict_html
    parser.feed(strict_html(body))
    if (config.get('listing_tag') or config.get('listing_class')) and not parser.scope_found:
        raise ValueError('Configured listing body was not found')
    observations, seen, next_url = [], set(), None
    terms = config.get('include_terms', source.get('research_context', {}).get('search_terms', []))
    if config.get('include_root', True):
        observations.append({'title': source['label'], 'url': url, 'published_at': None, 'excerpt': '', 'page': None, 'institution': None})
        seen.add(url)
    for href, label, attrs in parser.links:
        link = urljoin(url, href).split('#')[0]
        classes = set(attrs.get('class', '').split())
        is_next = ('next' in attrs.get('rel', '').split() or {'next', 'page-numbers'} <= classes
                   or bool(config.get('next_label') and normalized(label) == normalized(config['next_label'])))
        if is_next:
            if not permitted_listing(source, link):
                raise ValueError('Unsafe continuation URL')
            next_url = link
            continue
        if config.get('publication_links'):
            continue
        if link in seen or not permitted_listing(source, link) or not label:
            continue
        text = normalized(label + ' ' + urlsplit(link).path)
        contest_link = re.search(r'\b(?:concursos?|editais|edital|certames?|retific\w*|homolog\w*|gabaritos?|provas?|arquivos?|anteriores|historico)\b',
                                 normalized(label + ' ' + urlsplit(link).path.replace('-', ' ').replace('_', ' ') + ' ' + urlsplit(link).query.replace('_', ' ')))
        year_archive = re.fullmatch(r'(?:19|20)\d{2}', label.strip())
        if terms and not contest_link and not year_archive and not any(normalized(term) in text for term in terms):
            continue
        if any(normalized(term) in text for term in config.get('exclude_terms', [])):
            continue
        observations.append({'title': label, 'url': link, 'published_at': None, 'excerpt': '', 'page': None, 'institution': None})
        seen.add(link)
    if config.get('publication_links'):
        from .publication_links import publication_resources
        for item in publication_resources(url, body, config.get('exclude_terms', []),
                                          scope_tag=config.get('listing_tag'), scope_class=config.get('listing_class')):
            if item['url'] not in seen and permitted_listing(source, item['url']):
                observations.append({'title': item['label'], 'url': item['url'], 'published_at': None,
                                     'excerpt': '', 'page': None, 'institution': None})
                seen.add(item['url'])
    return observations, {'next_url': next_url, 'count': len(observations)}


def _mapped_row(row, source, listing_url):
    config = source['config']
    if any(str(field_at(row, key)) not in allowed for key, allowed in config.get('filters', {}).items()):
        return None
    result = {key: field_at(row, path) for key, path in config['fields'].items()}
    if 'url_template' in config:
        context = {key: value for key, value in row.items() if isinstance(value, (str, int, float))} if isinstance(row, dict) else {}
        for key, path in config.get('template_fields', {}).items():
            value = field_at(row, path, required=True)
            if not isinstance(value, (str, int, float)) or isinstance(value, bool):
                raise ValueError('URL template field must be scalar')
            context[key] = value
        result['url'] = render(config['url_template'], context)
    if not isinstance(result.get('title'), str) or not result['title'].strip():
        raise ValueError('Structured publication has no title')
    if not isinstance(result.get('url'), str):
        raise ValueError('Structured publication has no URL')
    result['url'] = urljoin(listing_url, result['url'])
    permitted = (permitted_record_target(source, result['url'], config['record_mapping'].get('kind', 'unresolved'))
                 if 'record_mapping' in config else permitted_listing(source, result['url']))
    if not permitted:
        raise ValueError('Publication URL is outside configured source origins')
    for key in ('published_at', 'excerpt', 'institution'):
        result.setdefault(key, '' if key == 'excerpt' else None)
        if result[key] is not None and not isinstance(result[key], str):
            raise ValueError('Invalid publication ' + key)
    if 'notice_id' in result or 'status_text' in result:
        result['contest_metadata'] = {key: result.pop(key) for key in ('notice_id', 'status_text') if key in result}
    metadata = result.get('contest_metadata')
    if metadata is not None and (not isinstance(metadata, dict) or set(metadata) - {'notice_id', 'status_text'}
            or any(not isinstance(value, str) or not value.strip() or len(value) > 500 for value in metadata.values())):
        raise ValueError('Invalid structured contest metadata')
    result.setdefault('page', None)
    if 'document_url' in result and result['document_url'] is not None:
        result['document_url'] = urljoin(listing_url, str(result['document_url']))
        permitted = (permitted_record_target(source, result['document_url'], 'attachment')
                     if 'record_mapping' in config else permitted_listing(source, result['document_url']))
        if not permitted:
            raise ValueError('Unsafe configured document URL')
    if 'record_mapping' in config:
        from .structured_records import typed_row
        result = typed_row(row, result, source, listing_url)
    return result


def parse_json(body, source, url):
    """Read configured JSON rows, totals and continuations without publisher-specific fields."""
    config = source['config']
    if 'embedded_json_id' in config:
        parser = Links(config['embedded_json_id'])
        from .html_encoding import strict_html
        parser.feed(strict_html(body))
        body = ''.join(parser.script)
        if not body:
            raise ValueError('Configured embedded JSON was not found')
    payload = json.loads(body)
    rows = field_at(payload, config.get('items_path', ''), required=True)
    if not isinstance(rows, list):
        raise ValueError('Configured listing items are not an array')
    flattened = []
    pending = list(reversed(rows))
    while pending:
        row = pending.pop()
        if not isinstance(row, dict):
            raise ValueError('Listing row must be an object')
        flattened.append(row)
        if len(flattened) > 20000:
            raise ValueError('Listing tree exceeds traversal limit')
        if 'children_path' in config:
            children = field_at(row, config['children_path'])
            if children is not None:
                if not isinstance(children, list):
                    raise ValueError('Listing children must be an array')
                pending.extend(reversed(children))
    if config.get('authority_directory') is True and 'record_mapping' in config:
        observations = _directory_json_rows(flattened, source, url)
    else:
        observations = [result for row in flattened if (result := _mapped_row(row, source, url)) is not None]
    pagination = config.get('pagination', {})
    total = field_at(payload, pagination['total_path'], required=True) if 'total_path' in pagination else None
    if total is not None and (type(total) is not int or total < 0):
        raise ValueError('Invalid listing total')
    next_value = field_at(payload, pagination['next_path']) if 'next_path' in pagination else None
    next_url = urljoin(url, next_value) if isinstance(next_value, str) and next_value else None
    if next_url and not permitted_listing(source, next_url):
        raise ValueError('Unsafe continuation URL')
    cursor_values = {key: field_at(rows[-1], path, required=True) for key, path in pagination.get('cursor_fields', {}).items()} if rows else {}
    if any(not isinstance(value, (str, int, float)) or isinstance(value, bool)
           or isinstance(value, str) and len(value) > 1000 for value in cursor_values.values()):
        raise ValueError('Invalid continuation cursor value')
    metadata = {'next_url': next_url, 'total': total, 'count': len(rows), 'cursor_values': cursor_values}
    if 'record_mapping' in config:
        from .structured_records import structured_exhaustion
        observations, proof = structured_exhaustion(payload, flattened, observations, source, total, next_url)
        metadata.update(proof)
    return observations, metadata


def _directory_json_rows(rows, source, url):
    from .structured_records import unreadable_directory_row
    config = source['config']
    # A nullable field in one institution is data; a configured path absent from
    # every row is a broken reader and must not be reported as successful coverage.
    for field in ('title', 'url'):
        if field == 'url' and 'url_template' in config:
            continue
        path = config['fields'].get(field)
        if not isinstance(path, str):
            raise ValueError('Directory reader requires its ' + field + ' field')
        present = False
        for row in rows:
            try:
                field_at(row, path, required=True)
            except ValueError:
                continue
            present = True
            break
        if rows and not present:
            raise ValueError('Configured directory ' + field + ' path was not found')
    records = []
    for index, row in enumerate(rows):
        try:
            result = _mapped_row(row, source, url)
        except (ValueError, KeyError, TypeError) as error:
            result = unreadable_directory_row(row, source, url, index, error)
        if result is not None:
            records.append(result)
    return records
