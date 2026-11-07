"""Validate publication samples while keeping publisher approval separate from extraction support."""
import hashlib
import re
import tempfile
import time
from pathlib import Path
from urllib.error import URLError, HTTPError
from urllib.parse import urlsplit

from collectors.banks import normalized
from collectors.protocols import Links
from collectors.publication_links import publication_resources, excluded_publication
from collectors.registry import validate_source, collect_target
from collectors.request_deadline import bounded_public_requests
from collectors.sources import PDF_LIMIT, archive_response, fetch
from .discovery_provider import public_https
from .job_queue import verify_lease
from .pdf_text import ExtractionError, extract_pdf
from .source_registry import SourceRegistry

VALIDATOR_VERSION = 12


def validate_candidate(repo, source_id, lease):
    """Test discovered or confirmed publishers without treating extraction success as legal authority."""
    registry = SourceRegistry(repo)
    entry = registry.get(source_id)
    if entry is None or entry['authority_status'] not in ('pending', 'approved', 'seeded'):
        return None
    policy = registry.dataset('discovery_policy.json')
    entry.pop('proposed_definition', None)
    with bounded_public_requests():
        result = probe_source(entry, policy, registry.dataset('coverage_policy.json'))
    entry['protocol_validation'] = result
    _install_validated_recipe(entry, result)
    from .ingestion_portal_probe import evaluate_gazette_portal
    evidence = evaluate_gazette_portal(repo, entry, result)
    if evidence is not None:
        entry['portal_edition_evidence'] = evidence
        if evidence['state'] == 'matched' and entry['authority_status'] == 'pending':
            from .ingestion_portal_probe import portal_authority_proof
            entry['authority_evidence'] = portal_authority_proof(repo, entry, evidence)
            entry['authority_status'] = 'approved'
    registry.revise(entry, entry['revision'], 'protocol_sample_validation', entry['next_check_at'], lease=lease)
    retry = policy['review_retry_seconds'] if result['status'] in ('sample_validated', 'navigation_validated') else policy['failure_retry_seconds']
    with repo.connection() as db:
        verify_lease(db, lease)
        db.execute('UPDATE source_validation_tasks SET next_check_at=? WHERE source_id=?',
                   (int(time.time()) + retry, source_id))
    if entry.get('definition') is None or result['status'] in ('blocked', 'unsupported'):
        from .source_repair import request_source_repair
        request_source_repair(repo, source_id, priority=40 if lease.get('priority', 0) > 0 else -10)
    return {'source': source_id, 'status': result['status']}


def _install_validated_recipe(entry, result):
    proposal = entry.get('proposed_definition')
    if proposal is None:
        return
    typed = any(key in proposal['config'] for key in ('record_reader', 'record_mapping'))
    if typed and result.get('enumeration_verified') is True and result['status'] == 'sample_validated':
        from .ingestion_authority import qualified_definition
        # Reader readiness may improve independently; the legal publisher namespace and approval stay unchanged.
        entry['definition'] = qualified_definition({**entry, 'definition': proposal})
    elif entry['authority_status'] in ('approved', 'seeded') and entry.get('definition') is None:
        entry['definition'] = proposal
        entry['url'] = proposal['url']


def probe_source(entry, policy, coverage):
    """Verify actual publication downloads before proposing a reusable reader."""
    entry.pop('proposed_definition', None)
    result = {'status': 'unsupported', 'reason': 'no_supported_document_links', 'samples': [], 'errors': [], 'pages': []}
    try:
        if entry.get('reader_template') is not None:
            _probe_configured(entry, policy, coverage, result)
        elif (entry['kind'] == 'institution' and isinstance(entry.get('definition'), dict)
              and any(key in entry['definition']['config'] for key in ('record_reader', 'record_mapping'))):
            _probe_configured({**entry, 'reader_template': entry['definition']}, policy, coverage, result)
        elif entry['kind'] == 'institution':
            _probe_institution(entry, policy, result)
        else:
            resources = _listing_resources(entry['url'], policy, result)
            for item in resources[:policy['max_sample_documents']]:
                try:
                    result['samples'].append(_read_sample(item['url'], policy, coverage, entry['kind']))
                except (OSError, URLError, ValueError, ExtractionError) as exc:
                    result['errors'].append(_failure(item['url'], exc))
                time.sleep(policy['request_interval_seconds'])
            _classify_samples(entry, result, policy)
    except (OSError, URLError, ValueError, ExtractionError) as exc:
        result.update(status='blocked', reason='listing_request_failed')
        result['errors'].append(_failure(entry['url'], exc))
    result.update(checked_at=int(time.time()), validator_version=VALIDATOR_VERSION, historical_coverage_verified=False)
    return result


def _probe_institution(entry, policy, result):
    from collectors.document_html import DocumentHTML
    from collectors.text_links import public_content_url
    from urllib.parse import urljoin
    url = public_https(entry['url'])
    if url is None:
        raise ValueError('Institution requires a public URL')
    body = fetch(url, timeout=policy['request_timeout_seconds'], permission={'roots': [url], 'exact': []})
    archive = archive_response('validation_pages', body, hashlib.sha256(body).hexdigest())
    result['pages'].append({'url': url, 'sha256': hashlib.sha256(body).hexdigest(), 'archive_key': archive})
    from .ingestion_institution_listing import acquire_institution_listing
    if acquire_institution_listing(entry, body, policy, result, fetch):
        return
    from .ingestion_institution_menu import acquire_institution_menu
    if acquire_institution_menu(entry, body, policy, result):
        return
    from .ingestion_institution_hierarchy import acquire_institution_hierarchy
    if acquire_institution_hierarchy(entry, body, policy, result):
        return
    from .ingestion_institution_sections import acquire_institution_sections
    if acquire_institution_sections(entry, body, policy, result):
        return
    parser = DocumentHTML()
    from collectors.html_encoding import strict_html
    parser.feed(strict_html(body))
    text = normalized(' '.join(parser.parts))
    terms = policy['contest_navigation_terms']
    links = [{'url': link, 'label': label} for href, label in parser.labeled_links
             if (link := public_content_url(urljoin(url, href))) is not None
             and urlsplit(link).hostname == urlsplit(url).hostname
             and any(normalized(term) in normalized(label + ' ' + urlsplit(link).path) for term in terms)
             and not excluded_publication(label + ' ' + link, policy['excluded_document_terms'])]
    contest_text = 'concurso publico' in text and 'edital' in text
    if len(text) < policy['minimum_sample_characters'] or not (links or contest_text):
        result['reason'] = 'no_contest_navigation_or_notice'
        return
    result.update(status='navigation_validated', reason='institution_contest_navigation_readable',
                  listing_url=url, navigation_links=links[:policy['max_pages']],
                  document_extraction_verified=False)
    # Navigation proves that discovery can start, not that a complete edital was extracted.
    entry['proposed_definition'] = validate_source({
        'label': entry['label'], 'url': url, 'adapter': 'html', 'role': 'institution',
        'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'geography': entry['geography'],
        'allowed_hosts': [urlsplit(url).hostname], 'path_prefix': urlsplit(url).path or '/', 'enabled': True,
        'config': {'include_root': True, 'include_terms': terms,
                   'exclude_terms': policy['excluded_document_terms']}})


def _probe_configured(entry, policy, coverage, result):
    template = validate_source(entry['reader_template'])
    reader = template['config'].get('record_reader')
    if isinstance(reader, dict) and reader.get('mode') == 'institution_menu' and 'membership_policy' not in reader:
        # A verified recheck must change the recipe revision so idle legacy menus are enumerated again.
        template = {**template, 'config': {**template['config'], 'record_reader': {**reader, 'membership_policy': 1}}}
    if any(key in template['config'] for key in ('record_reader', 'record_mapping')):
        from .ingestion_authority import qualified_definition
        template = qualified_definition({**entry, 'definition': template})
    if any(template[key] != entry[key] for key in ('geography', 'jurisdiction', 'branch')):
        raise ValueError('Reader template does not match publisher scope')
    context = entry.get('reader_research', {'states': [], 'search_terms': [], 'role_terms': []})
    batch = collect_target({**template, 'research_context': context}, document_limit=0,
                           page_limit=policy['max_pages'], lookback_days=7, force_refresh=True, inventory_only=True)
    if batch['status'] == 'failed':
        raise ValueError(batch['limitation'])
    listing_pages = list(batch['search_batch']['pages'])
    result['pages'] = list(listing_pages)
    for page in list(result['pages']):
        result['pages'].extend(page.get('request_evidence', []))
    result['listing_url'] = batch['url']
    if any(key in template['config'] for key in ('record_reader', 'record_mapping')):
        failure = batch['search_batch'].get('failure')
        verified = bool(listing_pages) and all('raw_rows' in page for page in listing_pages) and failure in (None, 'pagination_unproven')
        if failure == 'pagination_unproven':
            # Rows prove reader capability; missing publisher exhaustion still blocks coverage.
            verified = verified and all(type(page['raw_rows']) is int and page['raw_rows'] > 0
                and page.get('observations', 0) > 0 and page.get('exhaustion') == 'unknown' for page in listing_pages)
        if isinstance(reader, dict) and reader.get('mode') == 'auxiliary_event':
            verified = verified and all(page.get('observations') == 1 and page.get('auxiliary_map') for page in listing_pages)
        result.update(status='sample_validated' if verified else 'blocked',
                      reason='typed_listing_verified' if verified else 'typed_listing_incomplete',
                      enumeration_verified=verified, document_extraction_verified=False,
                      listing_receipt=batch['search_batch'])
        if isinstance(reader, dict) and reader.get('mode') == 'auxiliary_event':
            result['reason'] = 'auxiliary_event_capture_verified' if verified else 'auxiliary_event_capture_unqualified'
            result['auxiliary_event_verified'] = verified
        if verified:
            entry['proposed_definition'] = template
        return
    _configured_samples(batch, template, policy, coverage, result)
    if any(sample['status'] == 'readable' for sample in result['samples']):
        result.update(status='sample_validated', reason='configured_publication_readable')
        entry['proposed_definition'] = template
    elif result['errors']:
        result.update(status='blocked', reason='document_request_failed')
    elif any(sample['status'] == 'needs_ocr' for sample in result['samples']):
        result.update(status='needs_ocr', reason='scanned_document')


def _configured_samples(batch, template, policy, coverage, result):
    from collectors.documents import read_document, publication_link_rank
    from collectors.catalog_scope import outside_catalog_window
    terms = template['config'].get('include_terms', [])
    pending = sorted(batch['observations'], key=lambda item: publication_link_rank({'url': item['url'], 'label': item['title']}, terms), reverse=True)
    visited = set()
    while pending and len(visited) < policy['max_pages'] and len(result['samples']) < policy['max_sample_documents']:
        item = pending.pop(0)
        url = item.get('document_url', item['url'])
        if url in visited or outside_catalog_window(batch['source'], url, item.get('title', '')):
            continue
        visited.add(url)
        try:
            document = read_document(batch['source'], url, context=item, discovered_from=item.get('discovered_from'))
            result['pages'].extend(document.get('transport_evidence', []))
            isolated = template['config'].get('document', {}).get('isolated')
            if template['role'] == 'institution' and document['media_type'] != 'application/pdf' and not isolated:
                result['pages'].append({'url': url, 'archive_key': document['archive_key']})
                children = document['linked_documents'] + document['related_pages']
                terms = item.get('research_context', {}).get('search_terms', []) + template['config'].get('include_terms', [])
                children.sort(key=lambda child: publication_link_rank(child, terms), reverse=True)
                pending = [{**{key: value for key, value in item.items() if key != 'document_url'},
                            'url': child['url'], 'title': child['label'], 'discovered_from': url}
                           for child in children] + pending
                continue
            result['samples'].append(_configured_sample(document, item, template, policy, coverage))
        except (OSError, URLError, ValueError, ExtractionError) as exc:
            result['errors'].append(_failure(url, exc))


def _configured_sample(document, item, template, policy, coverage):
    text = ' '.join(page['text'] for page in document['pages'])
    dated_text = ' '.join((text + ' ' + str(item.get('published_at', ''))[:10]).split())
    dated = re.search(r'\b\d{1,2}[/-]\d{1,2}[/-]\d{4}\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2} de [a-z]+ de \d{4}\b', normalized(dated_text))
    normalized_text = normalized(text[:12000])
    publication = (template['config'].get('document', {}).get('isolated')
                   or any(normalized(term) in normalized_text for term in coverage['gazette_terms'] + template['config'].get('publication_markers', []))
                   or template['role'] == 'institution' and 'concurso publico' in normalized_text and 'edital' in normalized_text)
    readable = (document['status'] in ('extracted', 'extracted_partial') and dated and publication
                and not excluded_publication(text[:400], policy['excluded_document_terms'])
                and len(text) >= policy['minimum_sample_characters'])
    return {**{key: document[key] for key in ('url', 'sha256', 'archive_key')},
            'status': 'readable' if readable else 'needs_ocr' if document['status'] == 'needs_ocr' else 'inconclusive',
            'pages': len(document['pages']), 'excerpt': text[:600]}


def _listing_resources(url, policy, result):
    pending, seen, fallback = [public_https(url)], set(), []
    while pending and len(seen) < min(3, policy['max_pages']):
        current = pending.pop(0)
        if current in seen:
            continue
        seen.add(current)
        body = fetch(current, timeout=policy['request_timeout_seconds'])
        archive = archive_response('validation_pages', body, hashlib.sha256(body).hexdigest())
        result['pages'].append({'url': current, 'archive_key': archive})
        if body.startswith(b'%PDF-'):
            result['reason'] = 'static_document_only'
            return [{'url': current, 'label': 'Documento isolado'}]
        links = publication_resources(current, body, policy['excluded_document_terms'])
        relevant = [item for item in links if any(normalized(term) in normalized(item['label'] + ' ' + item['url'])
                                                for term in policy['publication_terms'])]
        if relevant:
            result['listing_url'] = current
            return relevant
        fallback.extend((current, item) for item in links)
        parser = Links()
        from collectors.html_encoding import strict_html
        parser.feed(strict_html(body))
        from urllib.parse import urljoin
        if parser.refresh_url:
            destination = public_https(urljoin(current, parser.refresh_url))
            if destination and urlsplit(destination).hostname == urlsplit(current).hostname and destination not in seen:
                pending.insert(0, destination)
        for href, label, _ in parser.links:
            link = public_https(urljoin(current, href))
            if excluded_publication(label + ' ' + href, policy['excluded_document_terms']):
                continue
            if link and urlsplit(link).hostname == urlsplit(current).hostname and any(normalized(term) in normalized(label) for term in policy['publication_terms']):
                if link not in seen and link not in pending:
                    pending.append(link)
        time.sleep(policy['request_interval_seconds'])
    if fallback:
        result['listing_url'] = fallback[0][0]
        return [item for listing, item in fallback if listing == result['listing_url']]
    return []


def _classify_samples(entry, result, policy):
    if result['reason'] == 'static_document_only':
        result['status'] = 'document_only'
    elif result['samples'] and any(sample['status'] == 'readable' for sample in result['samples']):
        result.update(status='sample_validated', reason='publication_sample_readable')
        entry['proposed_definition'] = _propose_mapping(entry, policy, result)
    elif any(sample['status'] == 'needs_ocr' for sample in result['samples']):
        result.update(status='needs_ocr', reason='scanned_document')
    elif result['samples']:
        result['reason'] = 'sample_not_confirmed_as_publication'
    elif result['errors']:
        result.update(status='blocked', reason='document_request_failed')


def _failure(url, error):
    reason = str(error.reason) if isinstance(error, URLError) else str(error)
    return {'url': url, 'type': type(error).__name__, 'message': reason[:500],
            'http_status': error.code if isinstance(error, HTTPError) else None}


def _read_sample(url, policy, coverage, kind='gazette'):
    body = fetch(url, timeout=policy['request_timeout_seconds'], limit=PDF_LIMIT)
    if not body.startswith(b'%PDF-'):
        raise ValueError('Publication did not return a PDF')
    digest = hashlib.sha256(body).hexdigest()
    archive = archive_response('validation_documents', body, digest)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'sample.pdf'
        path.write_bytes(body)
        status, pages = extract_pdf(str(path))
    text = normalized(' '.join(page['text'] for page in pages))
    header = text[:400]
    manual = excluded_publication(header, policy['excluded_document_terms'])
    gazette = any(normalized(term) in text[:12000] for term in coverage['gazette_terms'])
    dated = re.search(r'\b\d{1,2}[/-]\d{1,2}[/-]\d{4}\b|\b\d{1,2} de [a-z]+ de \d{4}\b', text) is not None
    publication = gazette if kind == 'gazette' else bool(re.search(r'\bconcurso publico\b', text))
    outcome = 'needs_ocr' if status == 'needs_ocr' else 'readable' if publication and dated and not manual and len(text) >= policy['minimum_sample_characters'] else 'inconclusive'
    return {'url': url, 'sha256': digest, 'archive_key': archive, 'status': outcome, 'pages': len(pages),
            'excerpt': ' '.join(page['text'] for page in pages)[:600]}


def _propose_mapping(entry, policy, result):
    listing = result['listing_url']
    samples = [sample['url'] for sample in result['samples'] if sample['status'] == 'readable']
    hosts = sorted({urlsplit(url).hostname for url in [listing, *samples]})
    definition = {'label': entry['label'], 'url': listing, 'adapter': 'html', 'role': 'institution' if entry['kind'] == 'institution' else 'gazette',
                  'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'geography': entry['geography'],
                  'allowed_hosts': hosts, 'path_prefix': '/', 'enabled': True,
                  'config': {'include_root': False, 'publication_links': True,
                             'exclude_terms': policy['excluded_document_terms'],
                             'include_terms': [*policy['publication_terms'], '.pdf']}}
    if entry['kind'] == 'institution':
        definition['config'].update(include_root=True, publication_links=False,
                                    include_terms=['concurso público', 'edital'])
    return validate_source(definition)
