"""Test observed publication samples before proposing a reusable collector configuration."""
import hashlib
import re
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urljoin, urlsplit

from collectors.banks import normalized
from collectors.protocols import Links
from collectors.registry import validate_source
from collectors.sources import PDF_LIMIT, archive_response, fetch
from .discovery_provider import public_https
from .job_queue import verify_lease
from .pdf_text import ExtractionError, extract_pdf
from .source_registry import SourceRegistry


def validate_candidate(repo, source_id, lease):
    """Persist sample validation independently of publisher approval and historical completeness."""
    registry = SourceRegistry(repo)
    entry = registry.get(source_id)
    if entry is None or entry['authority_status'] != 'pending':
        return None
    policy = registry.dataset('discovery_policy.json')
    entry.pop('proposed_definition', None)
    result = {'status': 'unsupported', 'samples': [], 'errors': []}
    try:
        listing = fetch(public_https(entry['url']), timeout=policy['request_timeout_seconds'])
        result['listing_archive'] = archive_response('validation_pages', listing, hashlib.sha256(listing).hexdigest())
        samples = _pdf_links(entry['url'], listing, policy['max_sample_documents'])
        for url in samples:
            result['samples'].append(_read_sample(url, policy, registry.dataset('coverage_policy.json')))
            time.sleep(policy['request_interval_seconds'])
        if listing.startswith(b'%PDF-'):
            result['status'] = 'document_only'
        elif result['samples'] and all(sample['status'] == 'readable' for sample in result['samples']):
            result['status'] = 'sample_validated'
            entry['proposed_definition'] = _propose_mapping(entry, policy, samples)
        elif any(sample['status'] == 'needs_ocr' for sample in result['samples']):
            result['status'] = 'needs_ocr'
    except (OSError, URLError, ValueError, ExtractionError) as exc:
        result['status'] = 'blocked'
        result['errors'].append(type(exc).__name__)
    entry['protocol_validation'] = {**result, 'checked_at': int(time.time()), 'historical_coverage_verified': False}
    registry.revise(entry, entry['revision'], 'protocol_sample_validation', entry['next_check_at'], lease=lease)
    with repo.connection() as db:
        verify_lease(db, lease)
        db.execute('UPDATE source_validation_tasks SET next_check_at=? WHERE source_id=?',
                   (int(time.time()) + policy['review_retry_seconds'], source_id))
    return {'source': source_id, 'status': result['status']}


def _pdf_links(url, body, limit):
    if body.startswith(b'%PDF-'):
        return [url]
    parser = Links()
    parser.feed(body.decode('utf-8', errors='replace'))
    links = [link for href, _, _ in parser.links
             if (link := public_https(urljoin(url, href))) is not None and urlsplit(link).path.lower().endswith('.pdf')]
    return list(dict.fromkeys(links))[:limit]


def _read_sample(url, policy, coverage):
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
    gazette = any(normalized(term) in text for term in coverage['gazette_terms'])
    dated = re.search(r'\b\d{1,2}[/-]\d{1,2}[/-]\d{4}\b|\b\d{1,2} de [a-z]+ de \d{4}\b', text) is not None
    outcome = 'needs_ocr' if status == 'needs_ocr' else 'readable' if gazette and dated and len(text) >= policy['minimum_sample_characters'] else 'inconclusive'
    return {'url': url, 'sha256': digest, 'archive_key': archive, 'status': outcome, 'pages': len(pages)}


def _propose_mapping(entry, policy, samples):
    hosts = sorted({urlsplit(url).hostname for url in [entry['url'], *samples]})
    definition = {'label': entry['label'], 'url': entry['url'], 'adapter': 'html', 'role': 'gazette',
                  'jurisdiction': entry['jurisdiction'], 'branch': entry['branch'], 'geography': entry['geography'],
                  'allowed_hosts': hosts, 'path_prefix': '/', 'enabled': True,
                  'config': {'include_root': False, 'include_terms': [*policy['publication_terms'], '.pdf']}}
    return validate_source(definition)
