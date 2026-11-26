"""Run a bounded official-root acquisition with durable per-source checkpoints."""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import date, timedelta
from functools import partial
import json
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit

from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_content import inspect_edition, inspect_portal
from rebuild.listings.range_http import OfficialFetch, issuer_contexts
from rebuild.listings.range_retry_pages import RetryPages
from rebuild.listings.range_store import commit, previous
from rebuild.listings.runner import connect


KINDS = frozenset({'geographic_directory', 'institution_directory', 'institution_directory_portal',
                   'institution_portal', 'publication_directory', 'publication_discovery_service'})
ADAPTERS = frozenset({'dou', 'mg-jornal', 'dom', 'portal', 'geography', 'sinj', 'sigpub'})


def _bounded_json(path):
    if not 0 < path.stat().st_size <= 256 * 1024:
        raise ValueError('Bounded source configuration required')
    return json.loads(path.read_bytes())


def roots_and_profiles(registry_path, profile_path, selected):
    """Load only approved source roots and separately supplied reader settings."""
    registry, configuration = _bounded_json(registry_path), _bounded_json(profile_path)
    profiles = configuration.get('profiles')
    roots = registry.get('roots')
    if (configuration.get('version') != 1 or not isinstance(profiles, dict)
            or not isinstance(roots, list) or not 1 <= len(roots) <= 100):
        raise ValueError('Bounded official roots and v1 reader configuration required')
    result = {}
    for item in roots:
        key = item['id']
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', key) or key in result or item['kind'] not in KINDS:
            raise ValueError('Unique reviewed source root required')
        url = canonical_url(item['url'])
        adapter = 'geography' if item['kind'] == 'geographic_directory' else 'portal'
        profile = profiles.get(key, {'adapter': adapter, 'hosts': [urlsplit(url).hostname]})
        if (profile.get('adapter') not in ADAPTERS or not isinstance(profile.get('hosts'), list)
                or not 1 <= len(profile['hosts']) <= 20 or urlsplit(url).hostname not in profile['hosts']
                or any(urlsplit(canonical_url('https://' + host + '/')).hostname != host for host in profile['hosts'])
                or set(profile.get('bearer_hosts', [])) - set(profile['hosts'])):
            raise ValueError('Invalid reviewed source profile')
        result[key] = ({field: item[field] for field in ('id', 'kind', 'scope', 'branch')}, url, profile)
    if set(selected) - set(result):
        raise ValueError('Unknown official root selection')
    return [value for key, value in result.items() if not selected or key in selected]


def _daily_portal(profile):
    # The supplement form checks 26 volumes per day using the same request
    # budget as the other portal readers. Persist each day independently.
    return profile['adapter'] == 'portal' and (
        profile.get('protocol') in ('sp-doe-municipal-daily', 'sp-doe-executive-chapter') or
        profile.get('protocol') == 'ba-imap-daily' or
        profile.get('protocol') in ('scoped-edition-daily', 'acre-diary-month', 'ciga-entity-daily', 'dom-es-daily', 'rr-diary-month',
                                    'tocantins-diary-search', 'amm-mt-entity-daily', 'assomasul-gazette',
                                    'amm-mg-gazette', 'municipal-dated-edition', 'doempi-issuer', 'municipal-html-diary') or any(
            reader.get('camara_journal_supplements') for reader in profile.get('supplements', ())))


def _tasks(roots, window):
    span = (window[1] - window[0]).days + 1
    if not 1 <= span <= 366:
        raise ValueError('A range must contain 1–366 official publication dates')
    registry = [row for row in roots if row[2]['adapter'] in ('geography', 'portal') and not _daily_portal(row[2])]
    readers = [row for row in roots if row[2]['adapter'] not in ('geography', 'portal') or _daily_portal(row[2])]
    for day in range(span):
        for root, url, profile in readers:
            yield (root, url, profile, window[0] + timedelta(days=day))
    for root, url, profile in registry:
        yield (root, url, profile, window[0])


def _scan_day(adapter, root, day, window, fetch, profile, deadline, anchors=(), listing_page=None):
    if adapter == 'geography':
        result = fetch(root)
        rows = json.loads(result.raw)
        if not isinstance(rows, list) or not rows:
            raise ValueError('unsupported_geography_response')
        return {'editions': [], 'publications': [], 'gaps': [], 'registry_rows': len(rows)}
    if adapter == 'portal':
        return _scan_portal(root, window, fetch, profile, deadline, anchors)
    if adapter == 'sinj':
        from rebuild.listings.range_sinj_intake import scan_sinj

        return scan_sinj(root, day, fetch, profile, deadline)
    if adapter == 'sigpub':
        from rebuild.listings.range_sigpub import scan

        return scan(root, day, fetch, profile, deadline, listing_page=listing_page)
    if adapter == 'dou':
        from rebuild.listings.range_dou import scan_day
        from rebuild.listings.range_dou_authorizations import capture_authorizations

        result = capture_authorizations(scan_day(root, day, fetch, profile=profile), day, fetch,
                                        history_profiles=profile.get('historical_role_archives'))
        if profile.get('trf6_recruitment_progress'):
            from rebuild.listings.range_trf6_dou_progress import capture_trf6_progress

            return capture_trf6_progress(result, day, fetch)
        return result
    from rebuild.listings.range_gazettes import pdf_from_edition, scan_bh, scan_mg
    reader = scan_bh if adapter == 'dom' else scan_mg
    result = reader(root, day, fetch, profile=profile)
    if profile.get('protocol') == 'jmg-municipal-print':
        from rebuild.listings.jmg_municipal_coverage import capture

        return capture(result, root, day, fetch, deadline)
    return _extract_editions(result, fetch, deadline, pdf_from_edition)


def _portal_root_gaps(root, window, profile, reason):
    sample = {'reason': reason, 'url': root, 'scope': profile['archive_scope']}
    if 'archive_receipt_version' not in profile:
        return [sample]
    days = [(window[0] + timedelta(days=offset)).isoformat() for offset in range((window[1] - window[0]).days + 1)]
    protocol = profile['protocol']
    if protocol == 'senado-journal-index':
        return [dict(sample, kind='senado_journal_index', stage='navigation', nominal_date=day, journal=journal)
                for journal in ('DSF', 'DCN') for day in days]
    kinds = {'senado-basf': 'senado_basf_calendar', 'camara-journal-calendar': 'camara_journal_calendar'}
    if protocol in kinds:
        sample.update(kind=kinds[protocol], stage='navigation')
    return [dict(sample, date=day) for day in days]


def _scan_portal(root, window, fetch, profile, deadline, anchors=()):
    from rebuild.listings.range_registry import scan_registry

    try:
        result = _portal_inventory(root, window, fetch, profile, deadline, anchors)
    except (ValueError, OSError) as error:
        gaps = (_portal_root_gaps(root, window, profile, str(error)[:240]) if 'archive_receipt_version' in profile
                else [{'reason': str(error)[:240], 'url': root}])
        result = {'editions': [], 'publications': [], 'gaps': gaps}
    for supplement in profile.get('supplements', ()):
        reader_profile = {**profile, **supplement}
        try:
            found = _portal_inventory(root, window, fetch, reader_profile, deadline)
        except (ValueError, OSError) as error:
            result['gaps'].extend(_portal_root_gaps(root, window, reader_profile, str(error)[:240]))
            continue
        for key in ('editions', 'publications', 'gaps', 'archive_coverage'):
            result.setdefault(key, []).extend(found.get(key, ()))
    if profile.get('additional_scope_gap'):
        result['gaps'].append({'reason': 'institution_publication_channels_unqualified', 'url': root,
                               'scope': profile['additional_scope_gap']})
    if 'directory' in profile:
        try:
            roster = scan_registry(root, fetch, profile['directory'])
        except (ValueError, OSError) as error:
            result['gaps'].append({'reason': str(error)[:240], 'url': root, 'kind': 'institution_directory'})
        else:
            result['gaps'].extend(roster['gaps'])
            result['registry_rows'] = roster['registry_rows']
            result['directory_coverage'] = roster['directory_coverage']
    return _extract_editions(result, fetch, deadline, lambda raw, _: raw)


def _portal_inventory(root, window, fetch, profile, deadline, anchors=()):
    from rebuild.listings.range_archive import inspect_archive

    protocol = profile.get('protocol')
    if protocol == 'ba-imap-daily':
        from rebuild.listings.range_ba_imap import scan

        return scan(root, window[0], fetch, profile, deadline)
    if protocol == 'scoped-edition-daily':
        from rebuild.listings.range_directory_edition import scan

        return scan(root, window[0], fetch, profile, deadline)
    if protocol == 'dom-es-daily':
        from rebuild.listings.range_dom_es import scan

        return scan(root, window[0], fetch, profile, deadline)
    if protocol == 'sp-doe-municipal-daily':
        from rebuild.listings.range_sp_doe import scan

        return scan(root, window[0], fetch, profile)
    if protocol == 'sp-doe-executive-chapter':
        from rebuild.listings.range_sp_chapter import scan

        return scan(root, window[0], fetch)
    if protocol == 'doempi-issuer':
        from rebuild.listings.range_doempi import scan

        return scan(root, window[0], fetch, profile, deadline)
    if protocol == 'municipal-html-diary':
        from rebuild.listings.range_municipal_html import scan

        return scan(root, window[0], fetch, profile)
    if protocol == 'municipal-dated-edition':
        from rebuild.listings.range_local_diary import scan

        return scan(root, window[0], fetch, profile, deadline)
    if protocol == 'assomasul-gazette':
        from rebuild.listings.source_assomasul import scan

        return scan(root, window[0], fetch, deadline)
    if protocol == 'amm-mg-gazette':
        from rebuild.listings.source_amm_mg import scan

        return scan(root, window[0], fetch, deadline)
    if protocol == 'amm-mt-entity-daily':
        from rebuild.listings.range_amm_mt import scan

        return scan(root, window[0], fetch, profile, deadline)
    if protocol == 'acre-diary-month':
        from rebuild.listings.range_acre import scan

        return scan(root, window, fetch, deadline)
    if protocol == 'ciga-entity-daily':
        from rebuild.listings.range_ciga import scan

        return scan(root, window[0], fetch, profile, deadline)
    if protocol == 'rr-diary-month':
        from rebuild.listings.range_roraima import scan

        return scan(root, window, fetch, deadline)
    if protocol == 'tocantins-diary-search':
        from rebuild.listings.range_tocantins import scan

        return scan(root, window, fetch, deadline)
    if protocol == 'dated-pdf-archive':
        from rebuild.listings.range_dated_pdf_archive import scan
        return scan(root, window, fetch, profile, deadline)
    if protocol == 'clic-contest-index':
        from rebuild.listings.range_verified_routes import scan_clic

        return scan_clic(root, fetch, profile, deadline)
    if protocol == 'collective-official-dossier':
        from rebuild.listings.range_collective_dossier import scan
        return scan(root, window, fetch, profile, deadline)
    if protocol == 'official-organizer-news':
        from rebuild.listings.range_organizer import scan
        return scan(root, window, fetch, profile)
    if protocol == 'official-organizer-contract-tail':
        from rebuild.listings.range_organizer_contract import scan
        return scan(root, window, fetch, profile)
    if protocol == 'annual-official-authorizations':
        from rebuild.listings.range_authority_index import scan_index
        return scan_index(root, window, fetch, profile)
    if protocol == 'institution-active-index':
        from rebuild.listings.range_active_index import scan_active_index

        return scan_active_index(root, window, fetch, profile, deadline, anchors=anchors)
    if protocol == 'dated-registration-roster':
        from rebuild.listings.range_unimontes_active import scan_unimontes

        return scan_unimontes(root, window, fetch, profile, deadline, anchors=anchors)
    if protocol == 'court-dspace':
        from rebuild.listings.range_court_dspace import scan_court_dspace

        return scan_court_dspace(root, window, fetch, profile, deadline)
    if protocol == 'senado-journal-index':
        from rebuild.listings.range_senado_journals import scan_senado_journal_archive

        return scan_senado_journal_archive(root, window, fetch, profile, deadline)
    if protocol == 'camara-journal-calendar':
        from rebuild.listings.range_camara_journal import scan_camara_journal

        return scan_camara_journal(root, window, fetch, profile)
    if protocol == 'member-archive-discovery':
        from rebuild.listings.range_member_archive import scan_member

        return scan_member(root, window, fetch, profile)
    if protocol in ('senado-basf', 'tcu-btcu'):
        from rebuild.listings.range_senado import scan_senado
        from rebuild.listings.range_tcu import scan_tcu

        reader = scan_senado if protocol == 'senado-basf' else scan_tcu
        return reader(root, window, fetch, profile)
    if protocol == 'pbh-recruitment':
        from rebuild.listings.range_pbh_recruitment import scan_pbh_recruitment

        return scan_pbh_recruitment(root, window, fetch, profile)
    if protocol == 'openapi-gazette':
        from rebuild.listings.range_almg import scan_almg

        return scan_almg(root, window, fetch, profile=profile)
    if protocol in ('daily-bulletin-calendar', 'edition-month-calendar'):
        from rebuild.listings.range_calendars import scan_calendar

        return scan_calendar(root, window, fetch, profile)
    if protocol == 'tjmg-month-calendar':
        from rebuild.listings.range_tjmg import scan_tjmg

        return scan_tjmg(root, window, fetch, profile=profile)
    if protocol == 'cmbh-dom-archive':
        from rebuild.listings.range_cmbh import scan_cmbh

        return scan_cmbh(root, window, fetch, profile=profile)
    if 'archives' in profile:
        return inspect_archive(root, window, fetch, profile)
    if 'directory' not in profile:
        return inspect_portal(root, window, fetch)
    return {'editions': [], 'publications': [], 'gaps': []}


def _extract_editions(result, fetch, deadline, decoder):
    attachments = list(result.get('attachments', ()))
    # Complete smaller sources before a large journal can consume the remaining shared deadline.
    for edition in sorted(result['editions'], key=lambda item: 'pdf_limit' in item):
        # TRF5 uses stateful row actions whose edition identity and PDF were already verified together.
        if edition.get('reader') in ('trf5_administrative_editions', 'dated_pdf_archive'):
            continue
        leads, gaps, evidence = inspect_edition(edition, fetch, fetch.directory, deadline, decoder)
        result['publications'].extend(leads)
        result['gaps'].extend(gaps)
        attachments.extend(evidence)
    result['attachments'] = attachments
    return result


def observe(task, window, directory, cache, deadline, *, fetch_class=OfficialFetch, contexts=None,
            anchors=(), deferred_anchors=0, listing_session=None):
    """Run a current reader and distinguish a verified empty listing from a gap."""
    root, url, profile, day = task
    if _daily_portal(profile):
        window = day, day
    adapter = profile['adapter']
    if listing_session is None or listing_session.fetch is None:
        fetch = fetch_class(url, profile, directory, deadline, cache=cache, contexts=contexts)
        if listing_session is not None:
            listing_session.fetch = fetch
    else:
        fetch = listing_session.fetch
    start = len(fetch.receipts)
    listing_page = listing_session.page if listing_session is not None else None
    try:
        content = _scan_day(adapter, url, day, window, fetch, profile, deadline, anchors, listing_page)
        if deferred_anchors:
            content['gaps'].append({'reason':'remaining_prior_openings_scheduled','count':deferred_anchors,'url':url})
        rooted_archive = any(item.get('pages') or item.get('listing_urls') or item.get('sha256')
                             for item in content.get('archive_coverage', ()))
        meaningful = content.get('registry_rows') or content['editions'] or content['publications'] or rooted_archive
        state = ('partial' if meaningful else 'blocked') if content['gaps'] else ('checked' if meaningful else 'empty')
    except (ValueError, OSError) as error:
        state = 'blocked'
        content = {'editions': [], 'publications': [], 'gaps': [{'reason': str(error)[:240], 'url': url}]}
    if 'archive_receipt_version' in profile:
        content['archive_receipt_version'] = profile['archive_receipt_version']
    return {'root': root, 'root_url': url, 'adapter': adapter, 'day': day.isoformat(), 'state': state,
            'window': [value.isoformat() for value in window], **content, 'requests': fetch.receipts[start:]}


def _export_attempt(connection, run_id, root_id, day, latest):
    if latest[0] != 2 or latest[3]['state'] != 'blocked':
        return latest, None
    original = previous(connection, run_id, root_id, day, attempt=1)
    if original is None or original[3]['state'] != 'partial':
        return latest, None
    # A failed retry cannot erase positive evidence from the same verified observation.
    retry = {'root_id': root_id, 'day': day.isoformat(), 'attempt': latest[0], 'receipt_digest': latest[2],
             'state': latest[3]['state'], 'gaps': latest[3]['gaps']}
    return original, retry


def scheduled_window(target, day):
    """Return the source-day window and whether it is the initial blind backfill."""
    bootstrap = target.get('scope_bootstrap')
    starting = bootstrap is not None and bootstrap['day'] == day.isoformat()
    lookback = bootstrap['days'] if starting else target['lookback']
    first = date.fromordinal(max(date.min.toordinal(), day.toordinal() - lookback))
    return (first, day - timedelta(days=1)), starting


def run_identity(roots, window, observation, *, blind=False):
    """Bind an observation to its exact source plan and inclusive dates."""
    version = 2 if any(_daily_portal(profile) for _, _, profile in roots) else 1
    identity = digest(canonical([version, roots, [day.isoformat() for day in window], observation]))
    return digest(canonical(['official-roots-only', identity])) if blind else identity


@contextmanager
def _checkpoint_export(work, export_name):
    # A publisher deferral can interrupt a scan before there is a completed export.
    stream = tempfile.NamedTemporaryFile(dir=work, prefix='.checkpoint-', delete=False)
    pending = Path(stream.name)
    try:
        with stream:
            yield stream
        pending.replace(work / export_name)
    finally:
        pending.unlink(missing_ok=True)


def run(connection, roots, window, observation, work, *, max_tasks, seconds, retry_gaps=False,
        retry_roots=(), observer=observe, export_name='checkpoints.jsonl', blind=False, reader_parents=None):
    """Resume unchanged checkpoints and seal a local export with their exact digests."""
    if not isinstance(export_name, str) or not re.fullmatch(r'checkpoints(?:-[0-9a-f]{32})?\.jsonl', export_name):
        raise ValueError('Invalid checkpoint export name')
    directory = work / 'bodies'
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    identity = run_identity(roots, window, observation, blind=blind)
    deadline = time.monotonic() + seconds
    cache, states = {}, Counter()
    slices, new, total, retry_pending, retries = 0, 0, 0, 0, []
    with _checkpoint_export(work,export_name) as stream:
        for task in _tasks(roots, window):
            root, url, profile, day = task
            root_id = root['id']
            input_digest = digest(canonical([root, url, profile, day.isoformat()]))
            stored = previous(connection, identity, root_id, day)
            total += 1
            retry = (stored is not None and retry_gaps and (not retry_roots or root_id in retry_roots)
                     and stored[0] == 1 and stored[3]['state'] in ('partial', 'blocked'))
            if (stored is None or retry) and slices < max_tasks and time.monotonic() < deadline:
                kwargs = {}
                roster = profile.get('protocol') == 'dated-registration-roster'
                if not blind and (profile.get('active_index_family') == 'pbh' or roster):
                    from rebuild.listings.active_anchor_store import observed_batch

                    anchors, deferred = observed_batch(connection,root_id,window[1],roster=roster)
                    kwargs = {'anchors':anchors,'deferred_anchors':deferred}
                task_cache = cache
                if profile.get('resume_public_pages'):
                    prior = stored[3] if retry else {}
                    task_cache = RetryPages(prior.get('requests', ()), prior.get('gaps', ()))
                # A single archive can use its explicit time budget. Batched roots still get a fair slice.
                slice_seconds = 300 if isinstance(task_cache, RetryPages) and max_tasks == 1 else 105
                until = min(deadline, time.monotonic() + slice_seconds)
                read = partial(observer, task, window, directory, task_cache, until, **kwargs)
                slices += 1
                if profile['adapter'] == 'sigpub':
                    from rebuild.listings.range_frontier import advance

                    payload = advance(connection, identity, root_id, day, directory, read, until, retry=retry)
                    if payload is None:
                        states['pending'] += 1
                        continue
                else:
                    payload = read()
                parent = reader_parents.get(root_id) if reader_parents else None
                stored = commit(connection, identity, root_id, day, 2 if retry else 1, input_digest, payload,
                                parent=parent, child_profile=profile)
                new += 1
            if stored is None:
                states['pending'] += 1
                continue
            if (stored[0] == 1 and stored[3]['state'] in ('partial', 'blocked')
                    and (not retry_roots or root_id in retry_roots)):
                retry_pending += 1
            stored, deferred = _export_attempt(connection, identity, root_id, day, stored)
            if deferred is not None:
                retries.append(deferred)
            attempt, source, receipt, result = stored
            if source != input_digest:
                raise RuntimeError('Checkpoint no longer matches its root and date')
            states[result['state']] += 1
            stream.write(canonical({'run_id': identity, 'attempt': attempt, 'receipt_digest': receipt,
                                    'input_digest': source, 'result': result}) + b'\n')
    return {'run_id': identity, 'task_count': total, 'new_checkpoints': new, 'states': dict(states),
            'retries_pending': retry_pending, 'failed_retries_with_preserved_evidence': retries}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--roots', type=Path, required=True)
    parser.add_argument('--profiles', type=Path, default=Path(__file__).with_name('range_sources.json'))
    parser.add_argument('--root', action='append', default=[])
    parser.add_argument('--start', type=date.fromisoformat, required=True)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    parser.add_argument('--observation', required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--max-tasks', type=int, default=40)
    parser.add_argument('--seconds', type=int, default=900)
    parser.add_argument('--retry-gaps', action='store_true')
    parser.add_argument('--retry-root', action='append', default=[], help='Restrict retries to a root in this run')
    parser.add_argument('--tls-issuers', type=Path, help='Reviewed missing issuer certificates for configured hosts')
    parser.add_argument('--blind', action='store_true', help='Discover from official roots without prior contest anchors')
    args = parser.parse_args()
    if (not 1 <= args.max_tasks <= 366 or not 1 <= args.seconds <= 1800
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', args.observation)):
        parser.error('A bounded task, observation and wall-time budget is required')
    roots = roots_and_profiles(args.roots, args.profiles, args.root)
    if args.retry_root and (not args.retry_gaps or set(args.retry_root) - {root['id'] for root, _, _ in roots}):
        parser.error('--retry-root requires --retry-gaps and a known root in this run')
    hosts = {host for _, _, profile in roots for host in profile['hosts']}
    contexts = issuer_contexts(args.tls_issuers, hosts) if args.tls_issuers else {}
    with connect() as connection:
        result = run(connection, roots, (args.start, args.end), args.observation, args.work,
                     max_tasks=args.max_tasks, seconds=args.seconds, retry_gaps=args.retry_gaps,
                     retry_roots=frozenset(args.retry_root), blind=args.blind,
                     observer=partial(observe, contexts=contexts))
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
