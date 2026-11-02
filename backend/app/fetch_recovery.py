"""Persist bounded deterministic fetch recovery under the original queue lease."""
import copy
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from collectors.documents import read_document, permitted_url
from collectors.fetch_recovery import (DocumentContentError, UnsupportedDocumentFormat,
    fetch_exclusion, replacement_links, recovered_html_scope)
from collectors.sources import fetch, archive_response, LIMIT
from collectors.public_session import request_public
from .job_queue import verify_lease


class FetchUnavailable(ValueError):
    """Stop identical retries while retaining evidence and the required recovery action."""


def recovery_category(error):
    """Separate repairable content errors from transient transport and bounded-reader failures."""
    if not isinstance(error, Exception):
        raise ValueError('Invalid fetch failure')
    if isinstance(error, HTTPError):
        return 'missing_url' if error.code in (404, 410) else 'http_' + str(error.code)
    if isinstance(error, UnsupportedDocumentFormat):
        return 'unsupported_format'
    if isinstance(error, DocumentContentError):
        return 'unexpected_content' if str(error).startswith('Expected PDF') else 'changed_html_scope'
    if 'download limit' in str(error):
        return 'size_limit'
    if 'redirect' in str(error) or 'authority' in str(error) or 'allowlist' in str(error):
        return 'authority_rejected'
    return 'transport_or_reader_error'


def fetch_document(repo, job, observation):
    """Try the original URL, then at most two official pages and one verified replacement."""
    if (not isinstance(job, dict) or not isinstance(job.get('payload'), dict)
            or type(job.get('attempts')) is not int or job['attempts'] < 1 or not isinstance(observation, dict)
            or any(not isinstance(job['payload'].get(key), str) for key in ('url', 'source_id', 'discovered_from'))):
        raise ValueError('Invalid recoverable fetch job')
    payload = job['payload']
    report = {'requested_url': payload['url'], 'checked_at': int(time.time()), 'outcome': 'attempting'}
    excluded = fetch_exclusion(payload['url'], observation, payload['source_id'])
    if excluded:
        report.update(outcome='excluded', category=excluded)
        _store_report(repo, job, report)
        raise FetchUnavailable(excluded)
    try:
        document = read_document(payload['source_id'], payload['url'], context=observation,
                                 discovered_from=payload['discovered_from'], timeout=min(30, 10 + 5 * (job['attempts'] - 1)))
        if 'fetch_recovery' in payload:
            report['outcome'] = 'available'
            _store_report(repo, job, report)
        return document
    except (HTTPError, URLError, OSError, ValueError) as error:
        category = recovery_category(error)
        report.update(category=category, original_error=str(error)[:400])
        if isinstance(error, HTTPError):
            error.close()
        if category in ('missing_url', 'unexpected_content', 'changed_html_scope'):
            return _recover_document(repo, job, observation, error, report)
        report['outcome'] = 'needs_reader' if category in ('unsupported_format', 'size_limit') else 'needs_authority' if category == 'authority_rejected' else 'retry'
        _store_report(repo, job, report)
        if report['outcome'] != 'retry':
            raise FetchUnavailable(category + ': ' + str(error)) from error
        raise


def _recover_document(repo, job, observation, error, report):
    payload = job['payload']
    source, failed = payload['source_id'], payload['url']
    candidates, receipts = {}, []
    if isinstance(error, DocumentContentError):
        scope = recovered_html_scope(error.body, observation) if report['category'] == 'changed_html_scope' else None
        if scope:
            context = copy.deepcopy(observation)
            config = context['source_definition']['config']['document']
            config.pop('html_class', None)
            config['html_tag'] = scope
            return _read_replacement(repo, job, context, failed, report, {'basis': 'verified_html_scope', 'tag': scope})
        for candidate in replacement_links(source, failed, failed, error.body, observation):
            candidates[candidate['url']] = {**candidate, **_page_receipt(source, failed, error.body)}
    pages = list(dict.fromkeys([payload['discovered_from'], observation['url'], observation.get('listing_url', ''),
                               observation.get('source_definition', {}).get('url', '')]))
    for page in [page for page in pages if page and page != failed and not urlsplit(page).path.lower().endswith(('.pdf', '.doc', '.zip'))][:2]:
        if not permitted_url(source, page, context=observation):
            continue
        try:
            definition = observation.get('source_definition')
            body = (fetch(page, timeout=20, limit=LIMIT) if definition is None else
                    request_public(definition, page, fetcher=fetch, timeout=20, limit=LIMIT))
            receipt = _page_receipt(source, page, body)
            receipts.append(receipt)
            for candidate in replacement_links(source, failed, page, body, observation):
                candidates[candidate['url']] = {**candidate, **receipt}
        except (HTTPError, URLError, OSError, ValueError) as failure:
            receipts.append({'page': page, 'error': str(failure)[:300]})
            if isinstance(failure, HTTPError):
                failure.close()
    report['pages_checked'] = receipts
    if len(candidates) != 1:
        report.update(outcome='unresolved', reason='no_unique_verified_replacement')
        _store_report(repo, job, report)
        raise FetchUnavailable(report['category'] + ': no unique official replacement was verified') from error
    candidate = next(iter(candidates.values()))
    return _read_replacement(repo, job, observation, candidate['url'], report, candidate)


def _page_receipt(source, page, body):
    digest = hashlib.sha256(body).hexdigest()
    return {'page': page, 'page_archive_key': archive_response(source, body, digest)}


def _read_replacement(repo, job, observation, url, report, evidence):
    payload = job['payload']
    report.update(resolved_url=url, evidence=evidence)
    try:
        document = read_document(payload['source_id'], url, context=observation,
                                 discovered_from=evidence.get('page', payload['discovered_from']), timeout=20)
    except (HTTPError, URLError, OSError, ValueError) as error:
        category = recovery_category(error)
        outcome = {'missing_url': 'unresolved', 'unsupported_format': 'needs_reader',
                   'size_limit': 'needs_reader', 'authority_rejected': 'needs_authority'}.get(category, 'replacement_failed')
        report.update(outcome=outcome, replacement_error=str(error)[:400])
        _store_report(repo, job, report)
        if outcome != 'replacement_failed':
            if isinstance(error, HTTPError):
                error.close()
            raise FetchUnavailable(category + ': verified replacement could not be downloaded') from error
        raise
    report['outcome'] = 'recovered'
    _store_report(repo, job, report)
    return {**document, 'fetch_recovery': report}


def _store_report(repo, job, report):
    with repo.connection() as db:
        verify_lease(db, job)
        db.execute('UPDATE worker_jobs SET payload=? WHERE id=?',
                   (json.dumps({**job['payload'], 'fetch_recovery': report}, ensure_ascii=False), job['id']))


def authorized_recovery(source, document, requested, observation, archive_root):
    """Recheck a shared replacement against each attachment origin's own authority and identity."""
    if not isinstance(document, dict) or not isinstance(observation, dict) or not isinstance(requested, str):
        raise ValueError('Invalid recovered attachment')
    report = document.get('fetch_recovery', {})
    evidence = report.get('evidence', {})
    key = evidence.get('page_archive_key', '')
    if (report.get('requested_url') != requested or report.get('resolved_url') != document['url']
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}/[a-f0-9]{64}', key)):
        return False
    body = (Path(archive_root) / key).read_bytes()
    if len(body) > 25 * 1024 * 1024 or hashlib.sha256(body).hexdigest() != key.split('/')[1]:
        return False
    return any(link['url'] == document['url'] for link in replacement_links(
        source, requested, evidence['page'], body, observation))
