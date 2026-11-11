"""Fetch user-configured public sources in archived, resumable bounded batches."""

import hashlib
import fcntl
import json
import os
import re
import tempfile
import shutil
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener

from .protocols import parse_html, parse_json, parse_spreadsheet, permitted_listing, request_for
from .transport import transport_url, PublicHTTPSHandler
from .catalog_scope import CATALOG_YEARS, excluded_observation, outside_catalog_window

LIMIT = 5 * 1024 * 1024
AUXILIARY_LIMIT = 2 * 1024 * 1024
PDF_LIMIT = 25 * 1024 * 1024

class SafeRedirect(HTTPRedirectHandler):
    def __init__(self, permission=None):
        super().__init__()
        self.permission = permission

    def redirect_request(self, request, fp, code, msg, headers, new_url):
        target = urlsplit(new_url)
        # Some publishers emit an obsolete HTTP Location; retry the same host over TLS only.
        if target.scheme == 'http' and target.hostname == urlsplit(request.full_url).hostname and target.port is None:
            new_url = urlunsplit(target._replace(scheme='https'))
        new_url = transport_url(new_url)
        if self.permission is not None:
            from .namespaces import permitted_request
            if not permitted_request(new_url, self.permission):
                raise ValueError('Redirect is outside its evidenced URL namespace')
        old, new = urlparse(request.full_url), urlparse(new_url)
        from .banks import public_url
        # Redirects are observed links too; the connection handler rejects private DNS answers.
        if (new.scheme != "https" or new.port != old.port
                or not public_url(new_url)
                or new.hostname.removeprefix('www.') != old.hostname.removeprefix('www.')
                or (new.hostname != old.hostname and request.has_header('Authorization'))):
            raise ValueError("Source attempted a cross-origin or insecure redirect")
        return super().redirect_request(request, fp, code, msg, headers, new_url)


def fetch(url, data=None, headers=None, timeout=30, limit=LIMIT, cookie_jar=None, permission=None):
    """Download an HTTPS response within an explicitly supported size limit."""
    from .request_deadline import bounded_transport
    if bounded_transport.get():
        from .deadline_fetch import fetch as bounded_fetch
        return bounded_fetch(url, data=data, headers=headers, timeout=timeout, limit=limit,
                             cookie_jar=cookie_jar, permission=permission)
    if limit not in (AUXILIARY_LIMIT, LIMIT, PDF_LIMIT):
        raise ValueError("Unsupported download limit")
    if cookie_jar is not None and not isinstance(cookie_jar, CookieJar):
        raise ValueError('Invalid anonymous cookie jar')
    url = transport_url(url)
    if permission is not None:
        from .namespaces import validate_permission, permitted_request
        validate_permission(permission)
        if not permitted_request(url, permission):
            raise ValueError('Request is outside its evidenced URL namespace')
    request = Request(url, data=data, headers={
        'User-Agent': os.environ.get('DENTRO_CRAWLER_USER_AGENT', 'Mozilla/5.0 (compatible; DentroCrawler/1.0)'),
        'Accept': 'text/html,application/json,application/pdf;q=0.9,*/*;q=0.8', **(headers or {})})
    from .banks import public_url
    if not public_url(url):
        raise ValueError('Source URL is not public HTTPS')
    handlers = [SafeRedirect(permission), PublicHTTPSHandler()]
    if cookie_jar is not None:
        handlers.append(HTTPCookieProcessor(cookie_jar))
    try:
        from .http_cache import revalidated_get, read_http_body
        if cookie_jar is None:
            body = revalidated_get(build_opener(*handlers), request, timeout, limit)
            if permission is not None and not permitted_request(body.http_evidence['final_url'], permission):
                raise ValueError('Cached response is outside its evidenced URL namespace')
            if data is None and not headers:
                from .browser_client import render_application_shell
                return render_application_shell(url, body, limit, permission=permission)
            return body
        with build_opener(*handlers).open(request, timeout=timeout) as response:
            if urlparse(response.geturl()).scheme != 'https':
                raise ValueError('Source redirected away from HTTPS')
            if permission is not None and not permitted_request(response.geturl(), permission):
                raise ValueError('Response is outside its evidenced URL namespace')
            return read_http_body(response, limit)
    except HTTPException as exc:
        raise URLError(exc) from exc


def archive_response(source_id, body, digest):
    """Atomically retain a source response in private, content-addressed storage."""
    if not isinstance(source_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',source_id):
        raise ValueError('Invalid source archive identity')
    if not isinstance(body,bytes) or len(body)>PDF_LIMIT or hashlib.sha256(body).hexdigest()!=digest:
        raise ValueError('Invalid source archive content')
    default = Path(os.environ.get("DENTRO_DATA_DIR", "./data")) / "source-archive"
    root = Path(os.environ.get("DENTRO_SOURCE_ARCHIVE", str(default)))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    folder = root / source_id
    folder.mkdir(mode=0o700, exist_ok=True)
    folder.chmod(0o700)
    key = f"{source_id}/{digest}"
    objects = root / '.objects'
    objects.mkdir(mode=0o700, exist_ok=True)
    # Aliases preserve each source's archive identity while identical bytes occupy one inode.
    with (objects / '.write-lock').open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        canonical = objects / digest
        if not canonical.exists():
            reserve = int(os.environ.get('DENTRO_DOWNLOAD_RESERVE_BYTES', str(2 * 1024 ** 3)))
            if reserve < 0:
                raise ValueError('Invalid archive disk reserve')
            if shutil.disk_usage(root).free < reserve + len(body):
                raise OSError('Archive disk reserve reached')
            fd, temporary = tempfile.mkstemp(dir=objects, prefix='.pending-')
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(body)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, canonical)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        elif hashlib.sha256(canonical.read_bytes()).hexdigest() != digest:
            raise ValueError('Canonical archive failed integrity verification')
        destination = root / key
        if not destination.exists():
            os.link(canonical, destination)
    return key


def enrich_batch(source_id, observations, offset, limit, retry_after=None, linked_offsets=None, discovery_cursors=None):
    """Visit a finite listing batch while deferring failed URLs until their retry time."""
    from .documents import enrich_observation, permitted_url
    eligible = []
    for index, item in enumerate(observations):
        from .admission import admitted_observation
        item = admitted_observation(source_id, item)
        observations[index] = item
        if item['admission']['action'] == 'exclude':
            continue
        url = item.get('document_url', item['url'])
        if outside_catalog_window(source_id, url, item.get('title', '')):
            observations[index] = excluded_observation(item)
            continue
        if permitted_url(source_id, url) and not urlparse(url).path.lower().endswith('.xlsx'):
            eligible.append(index)
    count = len(eligible)
    start = offset % count if count else 0
    processed = min(count - start, limit)
    deferred = 0
    for index in range(processed):
        observation_index = eligible[start + index]
        item = observations[observation_index]
        due = retry_after.get(item['url']) if retry_after else None
        if due and datetime.fromisoformat(due) > datetime.now(timezone.utc):
            item['document_retry_after'] = due
            deferred += 1
            continue
        options = {'linked_document_offset': linked_offsets.get(item['url'], 0)} if linked_offsets else {}
        if retry_after:
            options['document_retry_after'] = retry_after
        if discovery_cursors:
            options['discovery_cursor'] = discovery_cursors.get(item['url'])
        observations[observation_index] = enrich_observation(source_id, item, **options)
    return {'offset': start, 'processed': processed, 'total_candidates': count,
            'deferred': deferred, 'next_offset': (start + processed) % count if count else 0}


def _cached_listing(source_id, cursor):
    key = cursor.get('listing_cache')
    if key is None:
        return None
    if not isinstance(key, str) or not re.fullmatch(re.escape(source_id) + r'/[0-9a-f]{64}', key):
        raise ValueError('Invalid archived listing cache')
    default = Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive'
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(default)))
    body = (root / key).read_bytes()
    if hashlib.sha256(body).hexdigest() != key.split('/')[1] or len(body) > LIMIT:
        raise ValueError('Archived listing cache failed integrity validation')
    cached = json.loads(body)
    age = datetime.now(timezone.utc) - datetime.fromisoformat(cached['checked_at'])
    expected = {name: value for name, value in cursor.items() if name != 'listing_cache'}
    if cached['source'] != source_id or cached['entry_cursor'] != expected:
        raise ValueError('Archived listing cache does not match the query')
    return cached if timedelta() <= age <= timedelta(hours=6) else None


def _retain_listing_batch(source_id, result, observations, entry_cursor):
    record = {key: result[key] for key in ('url', 'sha256', 'archive_key', 'checked_at')}
    record.update(source=source_id, observations=observations,
                  entry_cursor={key: value for key, value in entry_cursor.items() if key != 'listing_cache'},
                  search_batch=result['search_batch'])
    body = json.dumps(record, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if len(body) > LIMIT:
        raise ValueError('Listing cache exceeded the download limit')
    return archive_response(source_id, body, hashlib.sha256(body).hexdigest())



def search_window(source, cursor, lookback_days):
    """Freeze a configured search interval and validate persisted public pagination state."""
    if type(lookback_days) is not int or not 1 <= lookback_days <= CATALOG_YEARS * 366:
        raise ValueError('Invalid search lookback')
    if cursor is None:
        end = date.today()
        cursor = {'source': source['id'], 'start_date': (end - timedelta(days=lookback_days)).isoformat(),
                  'end_date': end.isoformat(), 'page': source['config'].get('pagination', {}).get('start', 1)}
    if not isinstance(cursor, dict) or cursor.get('source') != source['id']:
        raise ValueError('Invalid source search cursor')
    start, end = date.fromisoformat(cursor['start_date']), date.fromisoformat(cursor['end_date'])
    if start > end or (end - start).days > CATALOG_YEARS * 366 or type(cursor['page']) is not int or cursor['page'] < 0:
        raise ValueError('Invalid source search range')
    if source['config'].get('date_partition')=='month':
        from .date_partitions import monthly_cursor
        cursor=monthly_cursor(cursor)
    if source['config'].get('date_partition') == 'day':
        cursor = {**cursor, 'publication_date': cursor.get('publication_date', cursor['start_date'])}
        if not start <= date.fromisoformat(cursor['publication_date']) <= end:
            raise ValueError('Publication date is outside the search range')
    if 'cursor_values' in cursor and (not isinstance(cursor['cursor_values'], dict)
            or set(cursor['cursor_values']) - source['config'].get('pagination', {}).get('cursor_fields', {}).keys()):
        raise ValueError('Unexpected continuation cursor fields')
    return dict(cursor)


def _next_cursor(source, cursor, metadata, page_observations):
    following = _next_page(source, cursor, metadata)
    if following is not None:
        return following
    if source['config'].get('date_partition')=='month':
        from .date_partitions import following_month
        return following_month(source,cursor)
    if source['config'].get('date_partition') != 'day':
        return None
    following_date = date.fromisoformat(cursor['publication_date']) + timedelta(days=1)
    if following_date > date.fromisoformat(cursor['end_date']):
        return None
    return {**{key: value for key, value in cursor.items() if key not in ('listing_cache', 'next_url', 'cursor_values', 'previous_page_sha256')},
            'publication_date': following_date.isoformat(), 'page': source['config'].get('pagination', {}).get('start', 1)}


def _next_page(source, cursor, metadata):
    config = source['config'].get('pagination', {})
    following = {key: value for key, value in cursor.items() if key not in ('listing_cache', 'next_url')}
    if metadata.get('next_url'):
        return {**following, 'page': cursor['page'] + 1, 'next_url': metadata['next_url']}
    if source['adapter'] != 'json' or not config:
        return None
    start, step = config.get('start', 1), config.get('step', 1)
    total = metadata.get('total')
    preceding = metadata.get('preceding_rows') if 'record_mapping' in source['config'] else (cursor['page'] - start) // step * config.get('page_size', metadata['count'])
    if 'record_mapping' in source['config'] and metadata['exhaustion'] == 'explicit_end':
        if total is not None and preceding is not None and preceding + metadata['count'] != total:
            raise ValueError('Terminal page does not reconcile with the advertised total')
        return None
    if 'next_path' in config:
        if total is not None and preceding is not None and preceding + metadata['count'] < total:
            raise ValueError('Publisher omitted continuation before the advertised total')
        return None
    if not metadata['count']:
        if total is not None and preceding is not None and total > preceding:
            raise ValueError('Publisher returned an empty page before the advertised total')
        return None
    if total is not None:
        consumed = (None if preceding is None else preceding + metadata['count']) if 'record_mapping' in source['config'] else (
            (cursor['page'] - start) // step + 1) * config.get('page_size', metadata['count'])
        if consumed is not None and consumed >= total:
            return None
    elif metadata['count'] < config.get('page_size', metadata['count']):
        return None
    values = metadata.get('cursor_values', {})
    if values and values == cursor.get('cursor_values'):
        raise ValueError('Publisher pagination did not advance')
    return {**following, 'page': cursor['page'] + step, **({'cursor_values': values} if values else {})}


def _listing_response_url(source, requested, body):
    observed = []
    for name, field in (('http_evidence', 'final_url'), ('browser_evidence', 'url')):
        if not hasattr(body, name):
            continue
        evidence = getattr(body, name)
        # Bounded transport preserves rendered bodies with a browser receipt and empty HTTP metadata.
        if name == 'http_evidence' and evidence == {} and hasattr(body, 'browser_evidence'):
            continue
        if (not isinstance(evidence, dict) or not isinstance(evidence.get(field), str)
                or not permitted_listing(source, evidence[field])):
            raise ValueError('Observed listing URL is outside the configured namespace or invalid')
        observed.append(evidence[field])
    if len(set(observed)) > 1:
        raise ValueError('HTTP and browser listing locations disagree')
    return observed[0] if observed else requested


def _listing_page(source, current):
    request_cursor = {**current, 'from_date': current['start_date'], 'to_date': current['end_date']}
    if source['adapter'] == 'form':
        from .form_protocol import form_listing
        body, parsed, metadata = form_listing(source, request_cursor)
        return source['url'], body, parsed, metadata
    from .public_session import request_public
    url, data, headers = request_for(source, request_cursor)
    options = {}
    if any(key in source['config'] for key in ('record_reader', 'record_mapping')):
        from .authority import configured_publisher_roots
        options['permission'] = {'roots': [root for root, _ in configured_publisher_roots(source)], 'exact': []}
    body = request_public(source, url, fetcher=fetch, data=data, headers=headers, **options)
    parser = {'html': parse_html, 'json': parse_json, 'spreadsheet': parse_spreadsheet}[source['adapter']]
    observed = _listing_response_url(source, url, body)
    try:
        parsed, metadata = parser(body, source, observed)
    except ValueError as error:
        mode = source['config'].get('record_reader', {}).get('mode')
        if mode not in ('institution_hierarchy', 'institution_sections', 'institution_menu'):
            raise
        if mode == 'institution_menu':
            return url, body, [], {'observed_url': observed, 'count': 0, 'raw_rows': 0, 'unresolved_rows': 1,
                'exhaustion': 'unknown', 'next_url': None, 'menu_map': {},
                'menu_error': 'menu_root_structure_unconfirmed'}
        if mode == 'institution_sections':
            return url, body, [], {'observed_url': observed, 'count': 0, 'raw_rows': 0, 'unresolved_rows': 1,
                'exhaustion': 'unknown', 'next_url': None, 'section_map': {},
                'section_error': 'section_root_structure_unconfirmed'}
        reason = ('hierarchy_budget_exhausted' if str(error) == 'institution_hierarchy_row_evidence_budget_exhausted'
                  else 'hierarchy_branch_structure_unconfirmed')
        parsed, metadata = [], {'observed_url': observed, 'raw_rows': 0, 'unresolved_rows': 1,
            'hierarchy_receipt': {'shape': 'unsupported', 'rows': [], 'institution_listing_complete': False},
            'hierarchy_error': reason}
    if 'month_calendar' in source['config']:
        from .month_calendar import calendar_exhaustion
        metadata=calendar_exhaustion(body,source,current,parsed,metadata)
    metadata['observed_url'] = observed
    if source['config'].get('date_partition')=='month':
        # A POST endpoint can serve many pages/months; its body is part of request identity.
        metadata['request_fingerprint']=hashlib.sha256(json.dumps([url,None if data is None else data.decode('utf-8')]).encode()).hexdigest()
    return url, body, parsed, metadata


def _listing(source, result, cursor, page_limit):
    if source['config'].get('record_reader', {}).get('mode') == 'auxiliary_event':
        from .auxiliary_event_protocol import collect_auxiliary_event
        return collect_auxiliary_event(source, result, cursor, fetch)
    if source['config'].get('record_reader', {}).get('mode') == 'institution_hierarchy':
        from .institution_hierarchy_cursor import collect_hierarchy_page
        return collect_hierarchy_page(source, result, cursor)
    cached = _cached_listing(source['id'], cursor)
    if cached is not None:
        result.update({key: cached[key] for key in ('url', 'sha256', 'archive_key', 'search_batch')})
        result['search_batch']['cached_listing'] = True
        return cached['observations']
    pages, observations, seen, failure, current = [], [], set(), None, dict(cursor)
    current.pop('listing_cache', None)
    for _ in range(page_limit):
        try:
            url, body, parsed, metadata = _listing_page(source, current)
            digest = hashlib.sha256(body).hexdigest()
            from .date_partitions import monthly_records,partition_key
            retained=monthly_records(current,parsed) if source['config'].get('date_partition')=='month' else parsed
            key = archive_response(source['id'], body, digest)
            if digest == current.get('previous_page_sha256') and not any(name in source['config'] for name in ('record_reader', 'record_mapping')):
                raise ValueError('Publisher repeated the preceding page')
            blocked = None
            typed = any(name in source['config'] for name in ('record_reader', 'record_mapping'))
            progress = None
            if typed:
                from .pagination_evidence import advance_evidence
                progress, blocked = advance_evidence(source, current, metadata, digest, url, parsed)
                total, consumed_rows = metadata.get('total'), progress['rows']
                if (total is not None and consumed_rows is not None and
                        (consumed_rows > total or metadata['exhaustion'] == 'explicit_end' and consumed_rows != total
                         or metadata.get('next_url') and consumed_rows >= total)):
                    blocked = blocked or 'publisher_total_mismatch'
            following = None if blocked else _next_cursor(source, current, metadata, parsed)
            if typed:
                preceding = metadata['preceding_rows']
                if metadata.get('total') is not None and preceding is not None and preceding + metadata['count'] == metadata['total']:
                    metadata['exhaustion'] = 'reconciled_total'
                partition_ended = following is None or partition_key(source,following) != partition_key(source,current)
                if (not metadata.get('next_url') and (source['adapter'] != 'json' or partition_ended)
                        and metadata['exhaustion'] not in ('explicit_end', 'reconciled_total')):
                    blocked = blocked or 'pagination_unproven'
                if preceding is None:
                    blocked = blocked or 'pagination_history_missing'
                if current.get('publication_date') and any(item['published_at'] is not None
                        and item['published_at'] != current['publication_date'] for item in parsed):
                    blocked = 'publisher_date_filter_mismatch'
            if blocked:
                following = {key: value for key, value in current.items() if key != 'previous_page_sha256'}
            if not blocked and following is not None and partition_key(source,following) == partition_key(source,current):
                following['previous_page_sha256'] = digest
            if not blocked and following is not None and progress is not None and (source['config'].get('date_partition')!='month' or partition_key(source,following)==partition_key(source,current)):
                following['pagination_evidence'] = progress
        except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError, UnicodeError) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            if not pages:
                raise
            failure = 'Página ' + str(current['page']) + ': ' + type(exc).__name__
            break
        observed = metadata.get('observed_url', url)
        pages.append({'url': observed, 'requested_url': url, 'sha256': digest, 'archive_key': key, 'page': current['page'],
                      'request_cursor': dict(current),
                      'observations': len(parsed), 'publisher_count': metadata.get('count'),
                      'publisher_total': metadata.get('total'), 'next_cursor': following})
        html_receipt = None
        if source['adapter'] == 'html' or 'embedded_json_id' in source['config']:
            from .html_encoding import encoding_evidence
            if 'section_error' in metadata or 'menu_error' in metadata:
                # Observed unusable bytes withdraw old group membership without
                # claiming an interpretation that the decoder could not prove.
                try:
                    html_receipt = encoding_evidence(body)
                except (ValueError, UnicodeError):
                    html_receipt = None
            else:
                html_receipt = encoding_evidence(body)
            if html_receipt is not None:
                pages[-1]['encoding_evidence'] = html_receipt
        if hasattr(body, 'http_evidence'):
            pages[-1]['http_evidence'] = body.http_evidence
        if hasattr(body, 'browser_evidence'):
            pages[-1]['browser_evidence'] = body.browser_evidence
        if 'request_evidence' in metadata:
            pages[-1]['request_evidence'] = metadata['request_evidence']
        if 'calendar_evidence' in metadata:
            pages[-1]['calendar_evidence']=metadata['calendar_evidence']
        if typed:
            pages[-1]['exhaustion'] = metadata['exhaustion']
            pages[-1]['raw_rows'] = metadata['raw_rows']
            pages[-1]['excluded_rows'] = metadata.get('excluded_rows', 0)
            pages[-1]['identity_rows'] = (len(parsed) if source['adapter'] == 'spreadsheet' else
                                          metadata['raw_rows'] - metadata.get('excluded_rows', 0))
            pages[-1]['record_keys'] = [item['record_key'] for item in parsed]
            pages[-1]['pagination_evidence'] = progress
            pages[-1]['unresolved_rows'] = metadata['unresolved_rows']
            if 'menu_receipt' in metadata:
                pages[-1]['menu_receipt'] = metadata['menu_receipt']
            if 'section_map' in metadata:
                pages[-1]['section_map'] = metadata['section_map']
            if source['config'].get('record_reader', {}).get('mode') == 'institution_menu':
                pages[-1]['menu_map'] = {item['record_key']: {
                    'semantic_digest': item['menu_membership']['semantic_digest'],
                    'html_decoding': item['html_decoding']} for item in parsed}
        if result['archive_key'] is None:
            result.update(url=url, sha256=digest, archive_key=key)
        for item in retained:
            record_identity = item['record_key'] if 'record_key' in item else item['url']
            if record_identity not in seen:
                item.update(source_definition={key: value for key, value in source.items() if key != 'research_context'},
                            research_context=source.get('research_context', {}), geography=source['geography'],
                            jurisdiction_hint=source['jurisdiction'])
                if 'record_key' in item:
                    item['listing_evidence'] = {'url': observed, 'requested_url': url, 'archive_key': key, 'sha256': digest, 'page': current['page']}
                    if 'menu_membership' in item:
                        item['listing_evidence']['menu_proof'] = {'kind': 'menu_leaf', 'policy': 1,
                            'url': observed, 'record_key': item['record_key'],
                            'semantic_digest': item['menu_membership']['semantic_digest']}
                    if item.get('record_locator', {}).get('kind') == 'html_section':
                        locator = item['record_locator']
                        item['listing_evidence']['section_proof'] = {'kind': 'html_section', 'policy': 1,
                            'url': observed, 'record_key': item['record_key'], 'locator': locator['locator'],
                            'semantic_path': locator['semantic_path'], 'semantic_digest': locator['semantic_digest']}
                    if html_receipt is not None:
                        item['listing_evidence']['encoding_evidence'] = html_receipt
                        item['listing_evidence']['http_evidence'] = dict(getattr(body, 'http_evidence', {}))
                        item['listing_evidence']['browser_evidence'] = dict(getattr(body, 'browser_evidence', {}))
                observations.append(item)
                seen.add(record_identity)
        if blocked:
            failure = blocked
            break
        current = following
        if current is None:
            break
    result['search_batch'] = {'pages': pages, 'pages_processed': len(pages), 'next_cursor': current,
                              'listing_complete': current is None, 'start_date': cursor['start_date'],
                              'end_date': cursor['end_date'], 'failure': failure, 'listing_checked_at': result['checked_at']}
    if any(name in source['config'] for name in ('record_reader', 'record_mapping')):
        dates = sorted(item['published_at'] for item in observations if item['published_at'] is not None)
        bounds = pages[-1].get('pagination_evidence', {}).get('bounds') if pages else None
        result['search_batch'].update(blocked=failure if failure in ('pagination_unproven', 'pagination_history_missing', 'publisher_date_filter_mismatch', 'publisher_pagination_cycle', 'publisher_total_changed', 'publisher_total_mismatch', 'pagination_evidence_budget_exhausted', 'publisher_result_cap_reached') else None,
            requested_window={'from_date': cursor['start_date'], 'to_date': cursor['end_date']},
            observed_date_bounds=bounds or ({'from_date': dates[0], 'to_date': dates[-1]} if dates else None),
            historical_coverage_verified=False)
        if source['config'].get('record_reader', {}).get('mode') == 'institution_sections' and result['search_batch']['blocked']:
            result['search_batch']['failure'] = None
    return observations


def collect(source_id, document_offset=0, document_limit=3, search_cursor=None, page_limit=20,
            lookback_days=7, document_retry_after=None, linked_document_offsets=None, force_refresh=False,
            discovery_cursors=None, pending_observations=None, inventory_only=False, followed_urls=None):
    """Collect one registered source with explicit progress, provenance and deferred retry work."""
    from .registry import target
    source = target(source_id)
    if source is None:
        raise ValueError('Unknown source')
    if type(document_offset) is not int or document_offset < 0 or type(document_limit) is not int or not 0 <= document_limit <= 10:
        raise ValueError('Invalid document batch')
    if type(page_limit) is not int or not 1 <= page_limit <= 100 or type(force_refresh) is not bool or type(inventory_only) is not bool:
        raise ValueError('Invalid collection options')
    if followed_urls is not None and (not isinstance(followed_urls, list) or any(not isinstance(url, str) for url in followed_urls)):
        raise ValueError('Invalid followed publication URLs')
    if inventory_only:
        document_offset, document_limit = 0, 0
    retained_offsets, retained_cursors = linked_document_offsets, discovery_cursors
    retained_retries = None if force_refresh else document_retry_after
    if search_cursor is not None and any(name in source['config'] for name in ('record_reader', 'record_mapping')):
        # Typed listings never resume document enrichment from a cached response.
        search_cursor = {name: value for name, value in search_cursor.items() if name != 'listing_cache'}
    if force_refresh and not (search_cursor is not None and any(
            name in source['config'] for name in ('record_reader', 'record_mapping'))):
        search_cursor, document_offset = None, 0
        discovery_cursors, linked_document_offsets, document_retry_after = None, None, None
    result = {'source': source_id, 'status': 'failed', 'checked_at': datetime.now(timezone.utc).isoformat(),
              'url': source['url'], 'sha256': None, 'archive_key': None, 'observations': [],
              'geography': source['geography'], 'source_definition': source, 'sweep_complete': False,
              'limitation': 'Somente fontes e termos configurados; conclusão do lote não comprova cobertura de todas as instituições.'}
    if inventory_only:
        result['metadata_only'] = True
    try:
        cursor = search_window(source, search_cursor, lookback_days)
        observations = _listing(source, result, cursor, page_limit)
        for observation in observations:
            observation['retain_documents'] = observation['url'] in (followed_urls or [])
        # Typed records cross the durable inspection/admission boundary before any document work.
        processable_indices = [index for index, item in enumerate(observations) if 'record_type' not in item]
        if document_limit and len(processable_indices) > document_limit and 'listing_cache' not in cursor:
            cursor['listing_cache'] = _retain_listing_batch(source_id, result, observations, cursor)
        processable = [observations[index] for index in processable_indices]
        result['document_batch'] = enrich_batch(source_id, processable, document_offset, document_limit,
                                                 document_retry_after, linked_document_offsets, discovery_cursors)
        for index, item in zip(processable_indices, processable):
            observations[index] = item
        batch = result['document_batch']
        if inventory_only:
            from .documents import permitted_url
            for item in observations:
                if ('record_type' in item or item.get('scope_excluded')
                        or not permitted_url(source_id, item.get('document_url', item['url']))):
                    continue
                if retained_cursors and item['url'] in retained_cursors:
                    item['discovery_cursor'] = retained_cursors[item['url']]
                elif retained_offsets is None or item['url'] not in retained_offsets:
                    item['discovery_cursor'] = {'pending': [item.get('document_url', item['url'])],
                                                'visited': [], 'inventory': [], 'banks': []}
        if batch['next_offset']:
            result['search_batch']['next_cursor'] = cursor
        result['search_batch']['documents_complete'] = batch['next_offset'] == 0
        result.update(status='partial', observations=observations)
        result['sweep_complete'] = not (batch['next_offset'] or result['search_batch']['next_cursor']
            or any(item.get('discovery_cursor') or item.get('linked_document_batch', {}).get('next_offset', 0) for item in observations))
        if source['role'] == 'gazette':
            from .lead_pipeline import enrich_gazette_leads
            enrich_gazette_leads(source_id, result, document_limit, document_retry_after, linked_document_offsets, discovery_cursors)
    except HTTPError as exc:
        result['limitation'] = 'Fonte retornou HTTP ' + str(exc.code) + '.'
        exc.close()
    except (URLError, OSError, ValueError, KeyError, TypeError, UnicodeError) as exc:
        result['limitation'] = 'Falha ao consultar ou interpretar a fonte: ' + type(exc).__name__
    from .pending import drain_pending
    if not inventory_only:
        drain_pending(source_id, result, pending_observations, retained_retries, retained_offsets,
                      retained_cursors, document_limit, document_offset)
    from .progress import collection_complete
    if collection_complete(result):
        result.update(status='success', limitation='Consulta concluída para esta fonte e período; não comprova cobertura nacional.')
    elif result['status'] != 'failed' and result.get('listing_status') != 'failed':
        result['limitation'] = 'Coleta em andamento; páginas e documentos restantes serão retomados automaticamente.'
    return result


def collect_all(preferences=None):
    """Collect only explicit, enabled sources from saved research preferences."""
    from .registry import collection_targets, collect_target
    return [collect_target(item) for item in collection_targets([] if preferences is None else preferences)]
