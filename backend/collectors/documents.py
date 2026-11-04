"""Collect public documents as review evidence, never as verified catalog facts."""
import hashlib
import importlib
import os
import re
import tempfile
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urldefrag, unquote, urljoin, urlparse

from .document_html import DocumentHTML
from .evidence import candidate_evidence
from .banks import bank_link, document_kind, normalized, publication_kind, public_url
from .sources import LIMIT, PDF_LIMIT, archive_response, fetch
from .text_links import public_content_url, text_links
from .association import document_association, expected_notices, link_association
from .catalog_scope import excluded_observation, outside_catalog_window, on_demand_document
from .authority import configured_publisher_roots, link_authority, publisher_role, source_host, merge_authorities

MAX_PDFS = 8
MAX_DISCOVERY_PAGES = 4
UNRELATED_PUBLICATION = re.compile(r'licitac|pregao|compras|premi[oa]|congresso|lusofonia|cooperacao|contratacoes-publicas')


def _publisher_roots(source, context):
    from .registry import target
    definition = context.get('source_definition') if context else None
    definition = target(source) if definition is None else definition
    if definition is None:
        return []
    scope = definition
    if not {'path_prefix', 'config'} <= definition.keys():
        # Old act snapshots omitted scope fields; only an actual registered grant can supply them.
        scope = target(source)
        if scope is None or not set(definition['allowed_hosts']) <= set(scope['allowed_hosts']):
            return []
    return configured_publisher_roots({**scope, 'role': definition['role'], 'allowed_hosts': definition['allowed_hosts']})


def permitted_url(source, url, discovered_from=None, context=None):
    """Require a configured publisher or an explicit contest authority chain."""
    if not isinstance(source, str) or not public_url(url):
        return False
    authorities = context.get('source_authorities', []) if context else []
    return publisher_role(url, _publisher_roots(source, context), authorities) is not None


def relevant_pdf(url, label=''):
    """Recognize reviewable notices, amendments, IT exams and public answer keys."""
    return document_kind(url, label) is not None




def extract_pdf(body, defer_allowed=True):
    module_name = 'backend.app.pdf_text' if __package__.startswith('backend.') else 'app.pdf_text'
    module = importlib.import_module(module_name)
    if defer_allowed and os.environ.get('DENTRO_DEFER_PDF_EXTRACTION') == '1':
        from pathlib import Path
        refresh_module = importlib.import_module(module_name.replace('pdf_text', 'pdf_refresh'))
        cache = Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'pdf-text-cache' / (hashlib.sha256(body).hexdigest() + '-v3.json.gz')
        cached = refresh_module._read_cache(cache)
        if cached is not None and cached.get('validation', {}).get('policy_version'):
            return cached['status'], cached['pages']
        return 'pending', []
    fd, path = tempfile.mkstemp(suffix='.pdf')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(body)
        return module.extract_pdf(path)
    finally:
        os.unlink(path)


def _within_organizer_contest(parent, link, label, context, bank):
    if bank is None or bank['landing_page'] or source_host(link) != source_host(parent):
        return True
    path = urlparse(parent).path.rstrip('/')
    if '.' in path.rsplit('/', 1)[-1]:
        path = path.rsplit('/', 1)[0]
    return (urlparse(link).path.startswith(path + '/')
            or _matches_contest_context({'url': link, 'label': label}, context))


def _relevant_links(source, url, links, context):
    from .registry import target
    from .publication_links import excluded_publication
    definition = context.get('source_definition') if context else None
    if definition is None:
        definition = target(source)
    excluded = definition['config'].get('exclude_terms', []) if definition is not None else []
    literal_urls = {item['url'] for item in context.get('literal_links', [])} if context else set()
    parent_role = publisher_role(url, _publisher_roots(source, context), context.get('source_authorities', []))
    parent_bank = bank_link(url) if parent_role == 'organizer' else None
    for href, label in links:
        if not expected_notices(context) and excluded_publication(unquote(href) + ' ' + label, excluded):
            continue
        if link_association(label, context):
            continue
        try:
            href = 'https://' + href if href.startswith('www.') else href
            link = urldefrag(urljoin(url, href))[0]
        except ValueError:
            continue
        link = public_content_url(link)
        if link is None:
            continue
        if not eligible_followup(source, url, link, label, context):
            continue
        kind = document_kind(link, label)
        if kind is None and not _within_organizer_contest(url, link, label, context, parent_bank):
            continue
        known = permitted_url(source, link, context=context)
        proof = None
        if not known:
            proof = link_authority(link, url, label, context or {}, _publisher_roots(source, context),
                                   context.get('source_authorities', []) if context else [], kind)
            if proof is None:
                continue
            if proof not in context.setdefault('source_authorities', []):
                context['source_authorities'].append(proof)
        role = publisher_role(link, _publisher_roots(source, context), context.get('source_authorities', []))
        bank = bank_link(href) if kind is None and role == 'organizer' else None
        relevant = bool(kind or _contest_page(url, link, label, context)
                        or re.search(r'banca|organizadora|organizacao|informa[cç][oõ]es', label, re.I)
                        or not label and href in literal_urls)
        if not relevant:
            continue
        if bank:
            link = bank['url']
        if not permitted_url(source, link, discovered_from=url, context=context):
            continue
        yield link, label, kind, bank


def discovered_links(source, url, links, context=None):
    """Follow contest and document evidence without treating navigation icons as organizers."""
    if (not isinstance(source, str) or not isinstance(url, str) or not isinstance(links, (list, tuple))
            or any(not isinstance(item, (list, tuple)) or len(item) != 2
                   or any(not isinstance(value, str) for value in item) for item in links)
            or context is not None and not isinstance(context, dict)):
        raise ValueError('Invalid observed publication links')
    context = {} if context is None else context
    context.setdefault('source_authorities', [])
    documents, banks, related = {}, {}, {}
    parent = urlparse(url)
    for link, label, kind, bank in _relevant_links(source, url, links, context):
        if bank:
            banks[link] = {**bank, 'discovered_from': url}
        if kind:
            documents.setdefault(link, {'url': link, 'label': label, 'kind': kind,
                                        'discovered_from': url})
        elif bank or ((permitted_url(source, link, context=context) or urlparse(link).hostname == parent.hostname)
                      and _contest_page(url, link, label, context)):
            related.setdefault(link, {'url': link, 'label': label, 'discovered_from': url})
    root_bank = bank_link(url) if publisher_role(url, _publisher_roots(source, context), context['source_authorities']) == 'organizer' else None
    if root_bank and root_bank['landing_page']:
        # A bank homepage represents many unrelated concursos; retain only identity matches.
        related = {link: item for link, item in related.items()
                   if _matches_contest_context(item, context)}
        documents = {link: item for link, item in documents.items()
                     if _matches_contest_context(item, context)}
    return list(documents.values()), list(banks.values()), list(related.values())


def _contest_page(parent, url, label, context):
    text = normalized(label + ' ' + urlparse(url).path)
    if re.search(r'licitac|pregao|compras|candidat', text):
        return False
    if re.search(r'queijo|culinar|cultural|fotograf|literar|premi[oa]|congresso|lusofonia|cooperacao|contratacoes-publicas', text):
        return False
    years = set(re.findall(r'\b20\d{2}\b', label))
    expected = {str(item['identifier']).split('/')[-1] for item in context.get('notice_identifiers', [])} if context else set()
    if years and expected and not years & expected:
        return False
    if re.search(r'concurso|edital|provas|gabaritos|processo-seletivo', text):
        return url != parent
    parent_path, path = urlparse(parent).path.rstrip('/'), urlparse(url).path.rstrip('/')
    if re.search(r'retific|comunicado|homologac|resultado', text):
        contest_parent = parent == context.get('url') or any(
            isinstance(record, dict) and record.get('role') == 'organizer'
            and source_host(record.get('url')) == source_host(parent)
            for record in context.get('source_authorities', []))
        return (url != parent and bool(parent_path) and path.startswith(parent_path + '/')
                and contest_parent
                and bool(re.search(r'concurso|edital', normalized(context.get('title', '')))))
    if re.fullmatch(r'arquivos?|anteriores|historico', normalized(label).strip()):
        return path.rsplit('/', 1)[0] == parent_path and url != parent
    if re.fullmatch(r'(?:19|20)\d{2}', label.strip()):
        return (url != parent and urlparse(url).path.rstrip('/')
                == urlparse(parent).path.rstrip('/') + '/' + label.strip())
    return False


def eligible_followup(source, parent, url, label, context):
    """Bound follow-up requests to current concurso documents and their relevant navigation."""
    if (not isinstance(source, str) or not isinstance(parent, str) or not isinstance(url, str)
            or not isinstance(label, str) or not isinstance(context, dict)):
        raise ValueError('Invalid follow-up target')
    text = normalized(label + ' ' + unquote(urlparse(url).path))
    from .fetch_recovery import fetch_exclusion
    if fetch_exclusion(url, context, source):
        return False
    if UNRELATED_PUBLICATION.search(text):
        return False
    # Official hosts also contain procurement and construction files; host authority is not relevance.
    if re.search(r'prestacao-de-contas|(?:^|/)obras/', text) and not re.search(r'\bconcurso\b', text):
        return False
    if outside_catalog_window(source, url, label) or on_demand_document(source, url, label):
        return False
    if link_association(label, context):
        return False
    return bool(document_kind(url, label) or _contest_page(parent, url, label, context)
                or re.search(r'\bbanca\b|organizadora|organizacao', normalized(label)))


def publication_link_rank(link, terms):
    """Prioritize recent explicit publication years, then the configured publication vocabulary."""
    if (not isinstance(link, dict) or any(not isinstance(link.get(key), str) for key in ('label', 'url'))
            or not isinstance(terms, (list, tuple)) or any(not isinstance(term, str) for term in terms)):
        raise ValueError('Invalid publication navigation evidence')
    text = normalized(link['label'] + ' ' + unquote(link['url']).replace('-', ' ').replace('_', ' '))
    years = [int(year) for year in re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)', text)]
    return (max(years) if years else 0, sum(normalized(term) in text for term in terms))


def _matches_contest_context(link, context):
    if not context:
        return False
    title = normalized(str(context.get('title', '')) + ' ' + str(context.get('institution', '')))
    generic = {'concurso', 'publico', 'edital', 'estado',
               'federal', 'instituto', 'fundacao', 'secretaria', 'municipal', 'tribunal',
               'regional', 'diario', 'executivo', 'pagina'}
    tokens = {word for word in re.findall(r'[a-z0-9]+', title) if len(word) >= 5 and word not in generic}
    candidate = normalized(link['label'] + ' ' + link['url'])
    return any(re.search(r'\b' + re.escape(word) + r'\b', candidate) for word in tokens)


def unresolved_links(source, url, links, act_context=False, context=None):
    """Keep observed unsupported public links visible without requesting their hosts."""
    gaps = {}
    for href, label in links:
        try:
            candidate = public_content_url(urldefrag(urljoin(url, href))[0])
        except ValueError:
            continue
        if (candidate and public_url(candidate) and not permitted_url(source, candidate, url, context)
                and (act_context or document_kind(candidate, label)
                     or re.search(r'concurso|edital|banca', label, re.I))):
            gaps[candidate] = {'url': candidate, 'label': label, 'discovered_from': url,
                               'reason': 'unregistered_public_host'}
    return list(gaps.values())


def unassociated_links(url, links, context):
    """Retain archival and different-notice references outside the focused concurso queue."""
    result = {}
    for href, label in links:
        association = link_association(label, context)
        if association:
            try:
                link = public_content_url(urldefrag(urljoin(url, href))[0])
            except ValueError:
                continue
            if link and public_url(link):
                result[link] = {'url': link, 'label': label, 'discovered_from': url,
                                'relationship': 'unassociated', 'notice_association': association}
    return list(result.values())


def decode_html(body):
    """Honor a supported declared charset, recording replacements for malformed source bytes."""
    try:
        return body.decode('utf-8'), False
    except UnicodeDecodeError:
        pass
    declared = re.search(br'charset\s*=\s*[\"\']?([A-Za-z0-9_-]+)', body[:8192], re.I)
    encoding = declared[1].decode('ascii').lower() if declared else 'utf-8'
    if encoding not in ('utf-8', 'utf8', 'iso-8859-1', 'latin1', 'windows-1252', 'cp1252'):
        encoding = 'utf-8'
    try:
        return body.decode(encoding), False
    except UnicodeDecodeError:
        return body.decode(encoding, errors='replace'), True


def _declared_organizer_links(parser):
    for index, (href, label) in enumerate(parser.labeled_links):
        if not label or index in parser.navigation_links:
            continue
        paragraph = parser.link_contexts.get(index, '')
        position = paragraph.rfind(label)
        if position < 0:
            continue
        # Only the declaration preceding this anchor establishes its role; a later
        # banca sentence in the same paragraph cannot turn a Diário Oficial into a banca.
        prefix = re.split(r'[.!?]\s+', paragraph[:position])[-1][-300:]
        if re.search(r'\bbanca\b|organizadora|executora|responsavel pela (?:execucao|organizacao)', normalized(prefix)):
            yield href, prefix + label


def read_document(source, url, context=None, discovered_from=None, timeout=10):
    """Archive an official root or an explicitly observed public child document."""
    context = {} if context is None else context
    if type(timeout) is not int or not 1 <= timeout <= 30:
        raise ValueError('Invalid document request timeout')
    context.setdefault('source_authorities', [])
    if not permitted_url(source, url, discovered_from, context):
        raise ValueError('Document URL is outside the source allowlist')
    from .registry import target
    definition = context.get('source_definition') if context else None
    definition = target(source) if definition is None else definition
    config = (definition.get('config', {}).get('document', {})
              if definition is not None and urlparse(url).hostname in definition['allowed_hosts'] else {})
    limit = PDF_LIMIT if (urlparse(url).path.lower().endswith('.pdf') or document_kind(url, 'Edital') or config.get('container') == 'json_base64') else LIMIT
    from .public_session import request_public
    transport_evidence = []
    if definition is not None and definition.get('adapter') == 'form' and context and url == context['url']:
        from .form_protocol import form_document
        body, transport_evidence = form_document(definition, context.get('form_publication'))
    else:
        options = {}
        if definition is not None and any(key in definition['config'] for key in ('record_reader', 'record_mapping')):
            options['permission'] = {'roots': [root for root, _ in _publisher_roots(source, context)], 'exact': [url]}
        body = (fetch(url, timeout=timeout, limit=limit, **options) if definition is None
                else request_public(definition, url, fetcher=fetch, timeout=timeout, limit=limit, **options))
    if hasattr(body, 'http_evidence'):
        transport_evidence.append({'protocol': 'https', **body.http_evidence})
    if hasattr(body, 'browser_evidence'):
        transport_evidence.append({'protocol': 'browser', **body.browser_evidence})
    media_type = 'application/pdf' if body.startswith(b'%PDF-') else 'text/html'
    digest = hashlib.sha256(body).hexdigest()
    archive_key = archive_response(source, body, digest)
    original, document_metadata, edition_pages = None, {}, None
    decoding_warning, literal_links, headings = False, [], []
    is_act = bool(config.get('isolated'))
    if config.get('container') == 'json_base64':
        import base64
        import json
        from .protocols import field_at
        encoded = field_at(json.loads(body), config['base64_path'], required=True)
        if not isinstance(encoded, str):
            raise ValueError('Embedded PDF field must be a base64 string')
        original = {'original_sha256': digest, 'original_archive_key': archive_key, 'content_format': 'json_base64'}
        body = base64.b64decode(encoded, validate=True)
        from .cms import encapsulated_pdf
        body, content_format = encapsulated_pdf(body)
        if content_format != 'pdf':
            original['content_format'] += '_' + content_format
        digest = hashlib.sha256(body).hexdigest()
        archive_key = archive_response(source, body, digest)
    if body.lstrip().startswith((b'{', b'[')) and 'text_path' in config:
        import json
        from .protocols import field_at
        payload = json.loads(body)
        text = field_at(payload, config['text_path'], required=True)
        if not isinstance(text, str) or not text.strip():
            raise ValueError('Configured document text was not found')
        parser = DocumentHTML()
        parser.feed(text)
        text = ''.join(parser.parts) if '<' in text else text
        for key in ('title', 'institution'):
            if key + '_path' in config:
                value = field_at(payload, config[key + '_path'], required=True)
                if not isinstance(value, str):
                    raise ValueError('Invalid configured document ' + key)
                document_metadata[key] = value
        pages, status, media_type = [{'page': None, 'text': text}], 'extracted', 'application/json'
        headings = parser.headings
        literal_links = [{**item, 'page': None} for item in text_links(text)]
        links = [link for index, link in enumerate(parser.labeled_links) if index not in parser.navigation_links]
        links.extend((item['url'], item['evidence']) for item in literal_links)
    elif body.startswith(b'%PDF-') or config.get('container') == 'cms':
        if config.get('container') == 'cms' and not body.startswith(b'%PDF-'):
            from .cms import encapsulated_pdf
            original = {'original_sha256': digest, 'original_archive_key': archive_key}
            body, content_format = encapsulated_pdf(body)
            digest = hashlib.sha256(body).hexdigest()
            archive_key = archive_response(source, body, digest)
            original['content_format'] = content_format
        media_type = 'application/pdf'
        module_name = 'backend.app.pdf_text' if __package__.startswith('backend.') else 'app.pdf_text'
        extraction_error = importlib.import_module(module_name).ExtractionError
        try:
            status, pages = (extract_pdf(body, defer_allowed=False) if is_act or config.get('page_field')
                             else extract_pdf(body))
        except (OSError, extraction_error) as exc:
            return {'url': url, 'sha256': digest, 'archive_key': archive_key,
                    'media_type': media_type,
                    **(original if original is not None else {}),
                    'status': 'extraction_failed', 'error': type(exc).__name__, 'evidence': [],
                    'pages': [], 'links': [], 'linked_documents': [], 'bank_links': [], 'related_pages': []}
        literal_links = [{**item, 'page': page['page']} for page in pages for item in text_links(page['text'])]
        links = [(item['url'], item['evidence']) for item in literal_links]
    else:
        from .fetch_recovery import DocumentContentError, UnsupportedDocumentFormat
        if body.startswith((b'PK\x03\x04', b'\xd0\xcf\x11\xe0', b'{\\rtf')):
            raise UnsupportedDocumentFormat('Official binary format requires a separate reader')
        if urlparse(url).path.lower().endswith('.pdf'):
            raise DocumentContentError('Expected PDF but source returned another format', body)
        parser = DocumentHTML(config.get('html_class'), config.get('html_tag'))
        html, decoding_warning = decode_html(body)
        parser.feed(html)
        headings = parser.headings
        if (config.get('html_class') or config.get('html_tag')) and not parser.scope_found:
            raise DocumentContentError('Configured document body was not found', body)
        text = ''.join(parser.parts)
        if 'acesso bloqueado' in text.casefold():
            raise ValueError('Source blocked automated access')
        if not text.strip():
            raise ValueError('Document has no HTML text')
        pages = [{'page': None, 'text': text}]
        status = 'extracted'
        literal_links = [{**item, 'page': None} for item in text_links(text)]
        links = [(href, parser.link_contexts.get(index, label)
                  if expected_notices(context) or normalized(label) in ('saiba mais', 'clique aqui', 'detalhes', 'acessar', 'baixar', 'download') else label)
                 for index, (href, label) in enumerate(parser.labeled_links)
                 if index not in parser.navigation_links]
        links.extend((item['url'], item['evidence']) for item in literal_links)
        links.extend(_declared_organizer_links(parser))
        from .publication_links import publication_resources
        links.extend((item['url'], item['label']) for item in publication_resources(
            url, body, scope_tag=config.get('html_tag'), scope_class=config.get('html_class')))
        embedded = public_content_url(url)
        if embedded is not None and embedded != url:
            links.append((embedded, context.get('title', '')))
    is_act = is_act and bool(pages)
    if config.get('page_field') and context is not None and pages:
        selected_page = context.get(config['page_field'])
        if type(selected_page) is not int or selected_page < 1:
            raise ValueError('Invalid configured publication page')
        edition_pages = pages
        pages = [page for page in pages if page['page'] == selected_page]
        if not pages:
            raise ValueError('Configured publication page was not found')
    if is_act:
        module_name = 'backend.app.notice_details' if __package__.startswith('backend.') else 'app.notice_details'
        issuer = importlib.import_module(module_name).notice_issuer({'url': url, 'pages': pages})
        if issuer is not None:
            # Search-result hierarchy can omit the acronym that the isolated act explicitly defines.
            context['institution'] = issuer['name']
    linked, banks, related = discovered_links(source, url, links, {**context, 'literal_links': literal_links,
        'act_isolated': is_act})
    if media_type == 'text/html':
        for href, label in parser.continuation_links:
            continuation = public_content_url(urljoin(url, href))
            if (continuation and permitted_url(source, continuation, context=context)
                    and publisher_role(url, _publisher_roots(source, context), context['source_authorities']) in ('institution', 'gazette')
                    and not any(item['url'] == continuation for item in related)):
                related.append({'url': continuation, 'label': label, 'discovered_from': url})
    if definition is not None:
        terms = definition['config'].get('include_terms', [])
        research = context.get('research_context', {}) if context else definition.get('research_context', {})
        related.sort(key=lambda link: publication_link_rank(link, terms + research.get('search_terms', [])), reverse=True)
    gaps = unresolved_links(source, url, links, act_context=is_act, context=context)
    observed_files = []
    if os.environ.get('DENTRO_CONTEST_FIRST') == '1':
        # Inventory-only links never enter automatic download traversal or bypass per-publication authority.
        inventory_context = {**context, 'source_authorities': list(context['source_authorities'])}
        observed_files, _, _ = discovered_links('history', url, links, inventory_context)
    return {'url': url, 'sha256': digest, 'archive_key': archive_key, 'status': status,
            'source_authorities': list(context['source_authorities']),
            'media_type': 'application/pdf' if body.startswith(b'%PDF-') else media_type,
            **({'transport_evidence': transport_evidence} if transport_evidence else {}),
            **({'kind': config['kind']} if 'kind' in config else {}),
            **document_metadata,
            **({'_edition_pages': edition_pages} if edition_pages is not None else {}),
            'publication_kind': publication_kind(pages),
            'evidence': candidate_evidence(pages, (context or {}).get('research_context', (target(source) or {}).get('research_context', {})).get('role_terms', [])), 'pages': pages,
            'decoding_warning': decoding_warning,
            'literal_links': literal_links,
            'headings': headings,
            **({'observed_files': observed_files} if observed_files else {}),
            'unassociated_links': unassociated_links(url, links, context),
            'discovery_gaps': gaps,
            **({'kind': 'gazette_act', 'act_isolated': True, 'act_url': url,
                'act_sha256': hashlib.sha256(pages[0]['text'].encode()).hexdigest(),
                'boundary_evidence': {'method': 'configured_document_body', 'start_confirmed':True, 'end_confirmed':True}} if is_act else {}),
            'links': [item['url'] for item in linked], 'linked_documents': linked,
            'bank_links': banks, 'related_pages': related,
            **(original if body.startswith(b'%PDF-') and original is not None else {})}


def _archive_candidate(source, url, retries, documents, errors, deferred, metadata=None, context=None,
                       discovered_from=None):
    retry_at = retries.get(url)
    if retry_at and datetime.fromisoformat(retry_at) > datetime.now(timezone.utc):
        deferred.append({'url': url, 'retry_at': retry_at})
        return None
    try:
        origin = metadata['discovered_from'] if metadata is not None else discovered_from
        document = read_document(source, url, context=context, discovered_from=origin)
        if metadata is not None:
            document.update(kind=metadata['kind'], label=metadata['label'],
                            discovered_from=metadata['discovered_from'],
                            publication_kind=publication_kind(document['pages'], metadata['label']))
        if context and context.get('diary_origin'):
            document['diary_origin'] = context['diary_origin']
            document['relationship'] = 'observed_link'
        association = document_association(document, context)
        if association is not None:
            document['notice_association'] = association
            if association['status'] != 'matched_notice':
                document['relationship'] = 'unassociated'
                origin = document.pop('diary_origin', None)
                if origin is not None:
                    document['discovery_origin'] = origin
        documents.append(document)
        return document
    except (HTTPError, URLError, OSError, ValueError, UnicodeError) as exc:
        errors.append({'url': url, 'error': f'HTTP {exc.code}' if isinstance(exc, HTTPError) else type(exc).__name__})
        if isinstance(exc, HTTPError):
            exc.close()
        return None


def _discover_pages(source, url, retries, cursor, context):
    root_url = url
    documents, errors, deferred = [], [], []
    candidates = {} if cursor is None else {item['url']: item for item in cursor['inventory']
        if permitted_url(source, item['url'], context=context)
        and not UNRELATED_PUBLICATION.search(normalized(item['label'] + ' ' + unquote(urlparse(item['url']).path)))
        and not outside_catalog_window(source, item['url'], item['label'], item['kind'])
        and not on_demand_document(source, item['url'], item['label'])}
    banks = {} if cursor is None else {item['id']: item for item in cursor['banks']}
    pending = [url] if cursor is None else list(cursor['pending'])
    origins = {} if cursor is None else dict(cursor.get('origins', {}))
    if cursor is None and context and permitted_url(source, context.get('discovered_from')):
        origins[url] = context['discovered_from']
    visited = set() if cursor is None else set(cursor['visited'])
    attempted = set()
    while pending and len(attempted) < MAX_DISCOVERY_PAGES:
        url = pending.pop(0)
        if not permitted_url(source, url, context=context):
            continue
        label = context.get('title', '') if context and url == context['url'] else ''
        if url != root_url and UNRELATED_PUBLICATION.search(normalized(unquote(urlparse(url).path))):
            continue
        if outside_catalog_window(source, url, label):
            continue
        if url in visited:
            continue
        if url in attempted:
            pending.append(url)
            break
        attempted.add(url)
        document = _archive_candidate(source, url, retries, documents, errors, deferred, context=context,
                                      discovered_from=origins.get(url))
        if document is None:
            pending.append(url)
            continue
        visited.add(url)
        if document.get('relationship') == 'unassociated':
            continue
        from .admission import inspected_decision
        admission = inspected_decision(source, document, context)
        if admission is not None:
            context['admission'] = admission
            candidates.clear()
            pending.clear()
            break
        for item in document['linked_documents']:
            if on_demand_document(source, item['url'], item['label']):
                continue
            candidates.setdefault(item['url'], item)
            origins[item['url']] = item['discovered_from']
        for item in document['bank_links']:
            banks.setdefault(item['id'], item)
        for item in document['related_pages']:
            if item['url'] not in visited:
                origins[item['url']] = item['discovered_from']
                pending.append(item['url'])
    inventory = [item for item in candidates.values() if item['url'] not in visited]
    # The bank migrated its archive; prioritize current, explicitly returned URLs over dead legacy links.
    prior = {item['url']: index for index, item in enumerate(cursor['inventory'])} if cursor else {}
    # Existing offsets refer to this exact order; newly discovered files join after its tail.
    inventory.sort(key=lambda item: (0, prior[item['url']]) if item['url'] in prior else
                   (1, {'edital': 0, 'amendment': 1, 'later_act': 2, 'gazette_edition': 3, 'exam': 4, 'answer_key': 5}[item['kind']],
                    normalized(item['label']).startswith('anexo')))
    pending = list(dict.fromkeys(item for item in pending if item not in visited))
    cursor = {'pending': pending, 'visited': sorted(visited), 'inventory': inventory,
              'banks': list(banks.values()), 'origins': origins,
              'source_authorities': list(context.get('source_authorities', []))} if pending else None
    return documents, errors, deferred, inventory, list(banks.values()), pending, cursor


def _scoped_cursor(source, cursor, context):
    if not isinstance(cursor, dict) or any(not isinstance(cursor.get(key), list)
            for key in ('pending', 'visited', 'inventory', 'banks')):
        raise ValueError('Invalid document discovery cursor')
    origins = cursor.get('origins', {})
    if not isinstance(origins, dict) or any(not public_url(child) or not public_url(parent)
                                           for child, parent in origins.items()):
        raise ValueError('Invalid discovery provenance')
    context['source_authorities'] = merge_authorities(context['source_authorities'], cursor.get('source_authorities', []))
    if any(not isinstance(url, str) for key in ('pending', 'visited') for url in cursor[key]):
        raise ValueError('Invalid discovery cursor URL')
    # Legacy cursors inherited arbitrary external links; authorization is required before resuming I/O.
    result = {**cursor, 'origins': dict(origins)}
    for key in ('pending', 'visited'):
        result[key] = [url for url in cursor[key] if permitted_url(source, url, context=context)]
    for key in ('inventory', 'banks'):
        result[key] = [item for item in cursor[key] if isinstance(item, dict)
                       and permitted_url(source, item.get('url'), context=context)]
    for item in result['inventory']:
        if (item.get('kind') not in ('exam', 'answer_key', 'edital', 'amendment', 'later_act', 'gazette_edition')
                or not isinstance(item.get('label'), str)
                or not permitted_url(source, item.get('discovered_from'), context=context)):
            raise ValueError('Invalid discovered document')
    if any(bank_link(item.get('url')) is None for item in result['banks']):
        raise ValueError('Invalid discovered bank')
    return result


def enrich_observation(source, observation, document_retry_after=None, linked_document_offset=0,
                       discovery_cursor=None):
    """Archive official and linked bank evidence, rotating the bounded PDF batch."""
    if not isinstance(observation, dict) or not isinstance(observation.get('url'), str):
        raise ValueError('Observation must have a URL')
    observation = {**observation, 'source_authorities': merge_authorities(observation.get('source_authorities', []))}
    if type(linked_document_offset) is not int or linked_document_offset < 0:
        raise ValueError('Invalid linked document offset')
    if document_retry_after is not None and not isinstance(document_retry_after, dict):
        raise ValueError('Invalid document retry map')
    if discovery_cursor is not None:
        discovery_cursor = _scoped_cursor(source, discovery_cursor, observation)
    retries = {} if document_retry_after is None else document_retry_after
    for url, timestamp in retries.items():
        if not isinstance(url, str) or not isinstance(timestamp, str):
            raise ValueError('Invalid document retry entry')
        if datetime.fromisoformat(timestamp).tzinfo is None:
            raise ValueError('Document retry timestamp must include timezone')
    if outside_catalog_window(source, observation['url'], observation.get('title', '')):
        return excluded_observation(observation)
    from .admission import admitted_observation
    observation = admitted_observation(source, observation)
    if observation['admission']['action'] == 'exclude':
        return observation
    document_url = observation.get('document_url', observation['url'])
    documents, errors, deferred, inventory, banks, pending, cursor = _discover_pages(source, document_url, retries, discovery_cursor, observation)
    act = next((document for document in documents if document.get('kind') == 'gazette_act'), None)
    if act:
        observation = {**observation, **{key: act[key] for key in ('title', 'institution') if key in act}}
        origin = {**observation.get('diary_origin', {}),
                  **{key: observation[key] for key in ('title', 'institution', 'published_at', 'page') if key in observation}}
        origin.update(source=source, act_url=act.get('act_url', act['url']), source_url=act['url'],
                      act_isolated=act['act_isolated'], sha256=act['sha256'], archive_key=act['archive_key'])
        origin.update({key: act[key] for key in ('act_sha256', 'boundary_evidence', 'notice_identifiers') if key in act})
        observation = {**observation, 'diary_origin': origin}
        act.update(diary_origin=origin, relationship='source_act')
        for document in documents:
            if document is not act and document.get('relationship') != 'unassociated':
                document.update(diary_origin=origin, relationship='observed_link')
    start = linked_document_offset % len(inventory) if inventory else 0
    count = min(MAX_PDFS, len(inventory) - start)
    for index in range(count):
        item = inventory[(start + index) % len(inventory)]
        _archive_candidate(source, item['url'], retries, documents, errors, deferred, item, observation)
    batch = {'offset': start, 'processed': count, 'total_candidates': len(inventory),
             'next_offset': (start + count) % len(inventory) if inventory else 0}
    return {**observation, 'documents': documents, 'document_errors': errors,
            'document_deferred': deferred, 'bank_discoveries': banks,
            'document_inventory': inventory, 'linked_document_batch': batch,
            'discovery_pages_deferred': pending, 'discovery_cursor': cursor}


def compare_versions(previous, current):
    """Compare URL and content hashes; missing documents are unknown, not deletions."""
    old = {doc['url']: doc['sha256'] for doc in previous}
    return [{'url': doc['url'], 'change': 'new' if doc['url'] not in old else 'changed',
             'previous_sha256': old.get(doc['url']), 'sha256': doc['sha256']}
            for doc in current if old.get(doc['url']) != doc['sha256']]
