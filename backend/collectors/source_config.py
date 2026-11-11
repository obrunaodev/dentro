"""Validate declarative source protocols at their user-input boundary."""
import re
import string

_FIELDS = {'title', 'url', 'published_at', 'excerpt', 'institution', 'page', 'journal_id', 'document_url', 'contest_metadata', 'notice_id', 'status_text',
           'institution_id', 'jurisdiction', 'branch', 'state', 'municipality_id', 'publisher_role', 'original_published_at'}


def _field_mapping(adapter, config):
    fields = config.get('fields', {})
    if not isinstance(fields, dict) or set(fields) - _FIELDS or any(not isinstance(path, str) or not path or len(path) > 500 for path in fields.values()):
        raise ValueError('Invalid field mapping')
    if adapter in ('json', 'spreadsheet') and not {'title', 'url'} <= set(fields) and not ('title' in fields and 'url_template' in config):
        raise ValueError('Structured listings require title and URL mappings')
    for path, choices in config.get('filters', {}).items():
        if not isinstance(path, str) or not isinstance(choices, list) or not choices or len(choices) > 100 or any(not isinstance(value, str) for value in choices):
            raise ValueError('Invalid configured row filter')


def _public_request(config):
    request = config.get('request', {})
    if set(request) - {'method', 'query', 'body', 'url', 'user_agent'} or request.get('method', 'GET') not in ('GET', 'POST'):
        raise ValueError('Invalid public request configuration')
    if 'query' in request and (not isinstance(request['query'], dict) or any(not isinstance(key, str) or not key for key in request['query'])):
        raise ValueError('Invalid request query')
    if 'body' in request and not isinstance(request['body'], (dict, list)):
        raise ValueError('Invalid request body')
    if 'url' in request and not isinstance(request['url'], str):
        raise ValueError('Invalid request URL')
    if 'user_agent' in request and (not isinstance(request['user_agent'], str) or not 1 <= len(request['user_agent']) <= 512
                                  or any(not 32 <= ord(char) <= 126 for char in request['user_agent'])):
        raise ValueError('Invalid public request User-Agent')
    pagination = config.get('pagination', {})
    if set(pagination) - {'parameter', 'start', 'step', 'page_size_parameter', 'page_size', 'total_path', 'next_path', 'cursor_fields', 'previous_page_parameter', 'result_cap'}:
        raise ValueError('Invalid pagination configuration')
    for key in ('parameter', 'page_size_parameter', 'total_path', 'next_path', 'previous_page_parameter'):
        if key in pagination and (not isinstance(pagination[key], str) or not pagination[key] or len(pagination[key]) > 500):
            raise ValueError('Invalid pagination field')
    for key in ('start', 'step', 'page_size'):
        if key in pagination and (type(pagination[key]) is not int or not 0 <= pagination[key] <= 10000 or key != 'start' and pagination[key] == 0):
            raise ValueError('Invalid pagination number')
    if 'result_cap' in pagination and (type(pagination['result_cap']) is not int or not 1 <= pagination['result_cap'] <= 1000000):
        raise ValueError('Invalid publisher result cap')
    if 'page_size_parameter' in pagination and 'page_size' not in pagination:
        raise ValueError('Pagination page size is required')
    cursor_fields = pagination.get('cursor_fields', {})
    if not isinstance(cursor_fields, dict) or len(cursor_fields) > 8 or any(
            not isinstance(key, str) or not key or not isinstance(path, str) or not path or len(path) > 500
            for key, path in cursor_fields.items()):
        raise ValueError('Invalid continuation cursor mapping')


def _safe_boundary_pattern(pattern):
    if not isinstance(pattern, str) or not pattern or len(pattern) > 300:
        raise ValueError('Invalid act boundary pattern')
    # User rules are a regular subset: no backreferences, lookarounds or repeated groups.
    if re.search(r'\\[1-9]|\(\?(?!:|P<|[aimsu]+\))', pattern) or re.search(r'\)[*+?{]', pattern):
        raise ValueError('Act boundary pattern contains unsupported backtracking constructs')
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ValueError('Invalid act boundary pattern') from exc


def _act_boundary_mapping(boundary):
    if set(boundary) - {'start_pattern', 'end_pattern', 'ignore_pattern', 'issuer_pattern', 'heading_start_pattern', 'heading_max_lines', 'section_end_pattern', 'identity_template', 'annex_start_pattern'}:
        raise ValueError('Invalid act boundary configuration')
    for key, pattern in boundary.items():
        if key not in ('heading_max_lines', 'identity_template'):
            _safe_boundary_pattern(pattern)
    if 'heading_max_lines' in boundary and (type(boundary['heading_max_lines']) is not int or not 2 <= boundary['heading_max_lines'] <= 12):
        raise ValueError('Heading line limit must be between 2 and 12')
    if 'heading_start_pattern' in boundary and 'start_pattern' not in boundary:
        raise ValueError('Heading buffer requires a complete start pattern')
    if 'issuer_pattern' in boundary and 'issuer' not in re.compile(boundary['issuer_pattern']).groupindex:
        raise ValueError('Issuer pattern requires a named issuer group')
    if 'identity_template' in boundary:
        if 'heading_start_pattern' not in boundary:
            raise ValueError('Act identity template requires a heading buffer')
        template = boundary['identity_template']
        if not isinstance(template, str) or not 1 <= len(template) <= 100:
            raise ValueError('Invalid act identity template')
        groups = re.compile(boundary.get('start_pattern', '')).groupindex
        try:
            fields = list(string.Formatter().parse(template))
        except ValueError as exc:
            raise ValueError('Invalid act identity template') from exc
        if not any(field for _, field, _, _ in fields) or any(
                field is not None and (field not in groups or spec or conversion)
                for _, field, spec, conversion in fields):
            raise ValueError('Act identity template requires literal named captures')


def _document_mapping(config):
    _act_boundary_mapping(config.get('act_boundary', {}))
    document = config.get('document', {})
    if set(document) - {'html_class', 'html_tag', 'text_path', 'title_path', 'institution_path', 'isolated', 'kind', 'container', 'page_field', 'base64_path', 'edition_date_pattern'}:
        raise ValueError('Invalid document mapping')
    for key, value in document.items():
        if key == 'isolated':
            if type(value) is not bool:
                raise ValueError('Invalid isolated document flag')
        elif not isinstance(value, str) or not value or len(value) > 500:
            raise ValueError('Invalid document mapping value')
    if document.get('container') not in (None, 'cms', 'json_base64'):
        raise ValueError('Unsupported document container')
    if document.get('container') == 'json_base64' and 'base64_path' not in document:
        raise ValueError('Embedded PDF requires a base64 field mapping')
    if document.get('html_tag') not in (None, 'main', 'article', 'section', 'div'):
        raise ValueError('Unsupported document body tag')
    if document.get('kind') not in (None, 'gazette_page', 'gazette_edition', 'gazette_act', 'edital', 'amendment', 'later_act', 'exam', 'answer_key'):
        raise ValueError('Unsupported document kind')
    if 'edition_date_pattern' in document:
        _safe_boundary_pattern(document['edition_date_pattern'])
        if 'date' not in re.compile(document['edition_date_pattern']).groupindex:
            raise ValueError('Edition date pattern requires a literal date capture')


def _monthly_request(config):
    from string import Formatter
    request=config.get('request',{})
    pending=[request.get('url',''),request.get('query',{})]
    if request.get('method','GET')=='POST':
        pending.append(request.get('body',{}))
    fields=set()
    while pending:
        value=pending.pop()
        if isinstance(value,dict):
            pending.extend(value.values())
        elif isinstance(value,list):
            pending.extend(value)
        elif isinstance(value,str):
            for _,name,spec,conversion in Formatter().parse(value):
                if name is not None and not spec and conversion is None:
                    fields.add(name)
    combined={'publication_month','partition_from_date','partition_to_date','from_date','to_date'}
    combined|={name+suffix for name in tuple(combined) for suffix in ('_br','_dmy')}
    separate='publication_year' in fields and bool(fields & {'publication_month_number','publication_month_padded'})
    if not fields & combined and not separate:
        raise ValueError('Monthly requests must bind the current month and year')


def _listing_mapping(config):
    if config.get('search_mode', 'combined') not in ('combined', 'each'):
        raise ValueError('Invalid search mode')
    if config.get('listing_tag') not in (None, 'main', 'article', 'section', 'div'):
        raise ValueError('Unsupported listing body tag')
    if 'listing_class' in config and (not isinstance(config['listing_class'], str)
            or not 1 <= len(config['listing_class']) <= 160 or any(char.isspace() for char in config['listing_class'])):
        raise ValueError('Listing class must name one HTML class')
    if config.get('date_partition') not in (None, 'day', 'month'):
        raise ValueError('Unsupported date partition')
    if 'public_session' in config:
        from .banks import public_url
        session = config['public_session']
        if (not isinstance(session, dict) or set(session) != {'url', 'token_path'}
                or not public_url(session['url']) or not isinstance(session['token_path'], str)
                or not 1 <= len(session['token_path']) <= 500):
            raise ValueError('Invalid anonymous portal session')
    template_fields = config.get('template_fields', {})
    if not isinstance(template_fields, dict) or len(template_fields) > 20 or any(
            not isinstance(key, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', key)
            or not isinstance(path, str) or not path or len(path) > 500 for key, path in template_fields.items()):
        raise ValueError('Invalid URL template fields')


def _form_mapping(adapter, config):
    if adapter != 'form':
        if 'form' in config:
            raise ValueError('Public form configuration requires the form adapter')
        return
    form = config.get('form')
    required = {'id', 'fields', 'event_parameter', 'submit_value', 'date_column', 'title_column', 'date_kind'}
    if not isinstance(form, dict) or set(form) != required:
        raise ValueError('Invalid public form configuration')
    for key in ('id', 'event_parameter', 'submit_value'):
        if not isinstance(form[key], str) or not 1 <= len(form[key]) <= 500:
            raise ValueError('Invalid public form control')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]{0,63}', form['event_parameter']):
        raise ValueError('Unsupported public form event parameter')
    if not isinstance(form['fields'], dict) or not 1 <= len(form['fields']) <= 50 or any(
            not isinstance(key, str) or not 1 <= len(key) <= 500 or not isinstance(value, str)
            or len(value) > 1000 for key, value in form['fields'].items()):
        raise ValueError('Invalid public form fields')
    if any(type(form[key]) is not int or not 0 <= form[key] <= 20 for key in ('date_column', 'title_column')):
        raise ValueError('Invalid public form publication columns')
    if form['date_column'] == form['title_column'] or form['date_kind'] not in ('publication', 'availability'):
        raise ValueError('Invalid public form publication date mapping')
    if any(key in config for key in ('pagination', 'date_partition', 'public_session', 'request')):
        raise ValueError('Public form uses its observed controls and bounded date window')


def validate_config(adapter, config):
    """Reject executable configuration and malformed protocol mappings before persistence."""
    if not isinstance(config, dict):
        raise ValueError('Adapter configuration must be an object')
    allowed = {'fields', 'items_path', 'embedded_json_id', 'url_template', 'request', 'pagination',
               'include_terms', 'exclude_terms', 'include_root', 'sheet', 'header_row', 'filters',
               'document', 'act_boundary', 'next_label', 'search_joiner', 'backfill', 'children_path',
               'search_mode', 'publication_links', 'date_partition', 'template_fields', 'public_session',
               'publication_markers', 'listing_tag', 'listing_class', 'form', 'record_reader',
               'namespace_query', 'acquisition_terms', 'record_mapping', 'authority_directory', 'directory_detail_reader','month_calendar'}
    if set(config) - allowed:
        raise ValueError('Unknown adapter configuration field')
    _listing_mapping(config)
    if 'month_calendar' in config:
        from .month_calendar import validate_month_calendar
        if adapter!='html' or config.get('date_partition')!='month' or 'record_reader' not in config:
            raise ValueError('Calendar evidence requires a typed monthly HTML listing')
        validate_month_calendar(config['month_calendar'])
    if 'authority_directory' in config and (config['authority_directory'] is not True
            or not any(key in config for key in ('record_reader', 'record_mapping'))):
        raise ValueError('Authority directories require typed contextual records')
    if 'directory_detail_reader' in config:
        if adapter != 'html' or config.get('authority_directory') is not True or 'record_reader' not in config:
            raise ValueError('Directory detail reader requires a typed HTML authority directory')
        from .directory_details import validate_detail_reader
        validate_detail_reader(config['directory_detail_reader'])
    if 'record_mapping' in config:
        from .structured_records import validate_record_mapping
        validate_record_mapping(adapter, config['record_mapping'])
        if '{search_terms}' in str(config.get('request', {})):
            raise ValueError('Typed readers must use acquisition_terms, not personal IT search filters')
    if 'record_reader' in config:
        from .listing_records import validate_record_reader
        menu = isinstance(config['record_reader'], dict) and config['record_reader'].get('mode') in ('institution_menu', 'institution_hierarchy', 'institution_sections', 'auxiliary_event')
        if adapter != 'html' or not menu and not (config.get('listing_tag') or config.get('listing_class')):
            raise ValueError('Typed HTML records require a declared listing content boundary')
        validate_record_reader(config['record_reader'])
        if '{search_terms}' in str(config.get('request', {})):
            raise ValueError('Typed readers must use acquisition_terms, not personal IT search filters')
    namespace = config.get('namespace_query', {})
    if not isinstance(namespace, dict) or len(namespace) > 8 or any(
            not isinstance(key, str) or not key or not isinstance(value, str) or not value
            for key, value in namespace.items()):
        raise ValueError('Invalid publisher query namespace')
    if 'acquisition_terms' in config and (not isinstance(config['acquisition_terms'], list)
            or len(config['acquisition_terms']) > 50 or any(not isinstance(term, str) or not term.strip()
                or len(term) > 160 for term in config['acquisition_terms'])):
        raise ValueError('Invalid acquisition terms')
    for key in ('request', 'pagination', 'document', 'act_boundary', 'filters'):
        if key in config and not isinstance(config[key], dict):
            raise ValueError('Invalid adapter ' + key)
    for key in ('backfill', 'include_root', 'publication_links'):
        if key in config and type(config[key]) is not bool:
            raise ValueError('Invalid adapter ' + key)
    for key in ('include_terms', 'exclude_terms', 'publication_markers'):
        if key in config and (not isinstance(config[key], list) or len(config[key]) > 50 or any(not isinstance(term, str) or not term or len(term) > 160 for term in config[key])):
            raise ValueError('Invalid listing terms')
    for key in ('items_path', 'embedded_json_id', 'url_template', 'sheet', 'next_label', 'search_joiner', 'children_path', 'listing_class'):
        if key in config and (not isinstance(config[key], str) or len(config[key]) > 4000):
            raise ValueError('Invalid adapter ' + key)
    if 'header_row' in config and (type(config['header_row']) is not int or not 1 <= config['header_row'] <= 1000):
        raise ValueError('Invalid spreadsheet header row')
    if config.get('date_partition')=='month' and not any(key in config for key in ('record_reader','record_mapping')):
        raise ValueError('Monthly partitions require typed publication records')
    _field_mapping(adapter, config)
    _public_request(config)
    if config.get('date_partition')=='month':
        _monthly_request(config)
    _document_mapping(config)
    _form_mapping(adapter, config)
