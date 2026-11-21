"""Qualify the complete amendment series for an approved department opening."""

import argparse
from datetime import date
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlsplit
from uuid import UUID

from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.workplace_amendments import _official_index
from rebuild.institutions.source import canonical, digest
from rebuild.events.act_snapshots import _lock
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.events.lifecycle_document_scope import is_amendment, is_opening
from rebuild.listings.dossier_signed_documents import current
from rebuild.listings.dossier_vacancy_acts import qualify_operation
from rebuild.listings.pilot_schedule import PROFILES
from rebuild.listings.range_department_amendments import _ROW, read_amendments
from rebuild.listings.range_department_roster import DepartmentOpening, _member_notice
from rebuild.listings.range_http import issuer_contexts
from rebuild.listings.range_unimontes_active import _pdf


def qualify(opening, artifacts, *, tls_issuers=None):
    """Bind every numbered amendment from the approved department index to exact opening bytes."""
    profiles = json.loads(PROFILES.read_bytes())['profiles'].values()
    owned = [profile for profile in profiles if profile.get('institution', {}).get('institution_id')
             == opening['identity']['issuer_id'] and profile.get('protocol') == 'dated-registration-roster']
    if len(owned) != 1 or not opening['facts'].get('department'):
        raise ValueError('Expected one approved department directory')
    profile, = owned
    host = urlsplit(opening['source']['url']).hostname
    if host not in profile['hosts']:
        raise ValueError('Opening host is outside the registered source profile')
    contexts = issuer_contexts(tls_issuers, set(profile['hosts']), selected_only=True) if tls_issuers else None
    deadline = monotonic() + 150
    fetch, member, root, department = _official_index(opening, artifacts, deadline, contexts)
    today = date.today()
    serial, year, day, url, related, full = _member_notice(member, department, today)
    if (member.url != root or (f'{serial}/{year}', day, url) != (
            opening['identity']['identifier'], opening['published_on'], opening['source']['url'])):
        raise ValueError('Registered department opening has changed')
    _, checksum = _pdf(fetch, member, url, deadline)
    if checksum != opening['source']['document_digest']:
        raise ValueError('Department opening differs from the signed PDF')
    operative = [(link, label) for link, label in related
                 if re.search(r'\b(?:anulacao|revogacao|ato complementar)\b', label)]
    rows = [_ROW.fullmatch(label) for _, label in related if re.match(r'^\d+[ªa] retificacao\b', label)]
    if any(row is None or row[2] != serial or row[3] not in (None, year) for row in rows):
        raise ValueError('Department index includes an unresolved amendment row')
    numbers = sorted(int(row[1]) for row in rows)
    if numbers != list(range(1, len(numbers)+1)) or len(numbers) > 18:
        raise ValueError('Official department amendment series is incomplete')
    result = {'official_acts':[], 'gaps':[]}
    read_amendments(result, fetch, DepartmentOpening(opening, member, related, full), profile['institution'],
                    (date.fromisoformat(day), today), today, deadline, version=2)
    if result['gaps'] or len(result['official_acts']) != len(numbers):
        raise ValueError('Department amendment coverage incomplete: '+json.dumps(result['gaps'], ensure_ascii=False))
    if len(numbers) + len(operative) > 18:
        raise ValueError('Official vacancy-table chain exceeds the acquisition budget')
    acts = result['official_acts'] + [qualify_operation(fetch, member, opening, profile['institution'],
                                     full, url, label, deadline) for url, label in operative]
    ordered = sorted(acts, key=lambda evidence:(evidence['published_on'],evidence['identity']['signed_on']))
    if len({(act['published_on'],act['identity']['signed_on']) for act in ordered}) != len(ordered):
        raise ValueError('Official vacancy-table publication order is ambiguous')
    if not ordered:
        return ordered
    last = ordered[-1]
    last['facts']['campus_chain'] = {
        'count': len(ordered),
        'digest': digest(canonical([act['source']['document_digest'] for act in ordered])),
        'index_digest': digest(member.raw),
    }
    return ordered


def _publish(connection, contest, before, acts):
    with connection.transaction():
        keys = {act_key(identity) for act in acts for identity in [act['identity'], *act['references']]}
        for key in sorted(keys):
            _lock(connection, key)
        _lock(connection, str(contest))
        if current(connection, contest, lock=True) != before:
            raise ValueError('Signed dossier changed during qualification')
        existing = {act_key(act['identity']):act for act in before[1]['acts']}
        qualified = {act_key(act['identity']):act for act in acts}
        if any(key not in qualified or qualified[key]['source']['document_digest'] != act['source']['document_digest']
               for key, act in existing.items() if is_amendment(act)):
            raise ValueError('Official directory no longer matches the previously signed amendment chain')
        results = []
        for act in acts:
            saved = existing.get(act_key(act['identity']))
            chain = act['facts'].get('campus_chain')
            if chain and saved and saved['source']['document_digest'] == act['source']['document_digest']:
                prior = saved['facts'].get('campus_chain', {})
                if (chain['digest'], chain['count']) == (prior.get('digest'), prior.get('count')):
                    act = saved
            result = publish_act(connection, act, contest_id=contest)
            if result['status'] not in ('queued','replayed'):
                raise ValueError('Department amendment could not bind to the existing opening')
            results.append(result)
    return results


_RECHECK = 'public.dentro_iaia_department_chain_recheck'
_POLL_LOCK = (174648508, 4)


def _due(connection):
    connection.execute(f"""INSERT INTO {_RECHECK} (contest_id)
        SELECT q.contest_id FROM public.dentro_iaia_dossier_queue q
        JOIN public.dentro_iaia_official_act_snapshot s
          ON (s.contest_id,s.revision)=(q.contest_id,q.act_revision)
        WHERE s.snapshot->>'lifecycle' NOT IN ('cancelled','finalized')
          AND EXISTS (SELECT 1 FROM jsonb_array_elements(s.snapshot->'acts') a
            WHERE a->'identity'->>'kind'='edital' AND (
                a->'facts' ? 'department_index_url'
                OR (a->'facts' ? 'department' AND a->'facts' ? 'retification_digest')))
        ON CONFLICT DO NOTHING""")
    return connection.execute(f"""SELECT r.contest_id FROM {_RECHECK} r
        JOIN public.dentro_iaia_dossier_queue q USING (contest_id)
        JOIN public.dentro_iaia_official_act_snapshot s
          ON (s.contest_id,s.revision)=(q.contest_id,q.act_revision)
        LEFT JOIN public.dentro_iaia_signed_dossier_daily j
          ON (j.contest_id,j.generation)=(q.contest_id,q.generation)
        WHERE r.next_attempt<=clock_timestamp() AND s.snapshot->>'lifecycle' NOT IN ('cancelled','finalized')
        ORDER BY (j.state='held') DESC NULLS LAST,r.next_attempt,r.contest_id LIMIT 1""").fetchone()


def _recheck(connection, contest, artifacts, tls_issuers):
    # Charge a retry window before any I/O so an interrupted process cannot loop on the same source.
    first, = connection.execute(f"""UPDATE {_RECHECK} SET next_attempt=clock_timestamp()+interval '1 hour'
        WHERE contest_id=%s RETURNING checked_at IS NULL""", (contest,)).fetchone()
    count, issue, queued = None, None, 0
    try:
        before = current(connection, contest)
        opening, = [act for act in before[1]['acts'] if is_opening(act)]
        with TemporaryDirectory(dir=artifacts) as directory:
            acts = qualify(opening, Path(directory), tls_issuers=tls_issuers)
        results = _publish(connection, contest, before, acts)
        count, queued = len(acts), sum(result['status'] == 'queued' for result in results)
        if first and count and not queued:
            connection.execute('''UPDATE public.dentro_iaia_signed_dossier_daily j
                SET state='pending',attempts=0,issue=NULL,next_attempt=clock_timestamp()
                FROM public.dentro_iaia_dossier_queue q
                WHERE (j.contest_id,j.generation)=(q.contest_id,q.generation)
                  AND j.contest_id=%s AND j.state='held' ''', (contest,))
    except (OSError, ValueError) as error:
        issue = str(error)[:240]
    status = 'held' if issue else 'verified'
    connection.execute(f"""UPDATE {_RECHECK} SET checked_at=clock_timestamp(),outcome=%s,issue=%s,
        amendment_count=%s,next_attempt=clock_timestamp()+interval '1 day' WHERE contest_id=%s""",
        (status, issue, count, contest))
    return {'state':status,'contest':str(contest),'amendments':count,'queued':queued,'issue':issue}


def poll(connection, artifacts, *, tls_issuers=None):
    """Check one due official directory with an independent PostgreSQL worker lock."""
    if not connection.execute('SELECT pg_try_advisory_lock(%s,%s)', _POLL_LOCK).fetchone()[0]:
        return {'state':'busy'}
    try:
        due = _due(connection)
        return _recheck(connection, due[0], artifacts, tls_issuers) if due else {'state':'idle'}
    finally:
        connection.execute('SELECT pg_advisory_unlock(%s,%s)', _POLL_LOCK)


def main():
    """Qualify or send the complete chain through the normal signed act outbox."""
    from rebuild.listings.runner import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('contest', type=UUID, nargs='?')
    parser.add_argument('--interval', type=int, choices=range(10,301), metavar='10–300')
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--tls-issuers', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if (args.interval is None) == (args.contest is None) or (args.interval is not None and args.apply):
        parser.error('Choose a polling interval or a single contest')
    args.artifacts.mkdir(parents=True, exist_ok=True)
    if args.interval is not None:
        while True:
            with connect() as connection:
                print(json.dumps(poll(connection, args.artifacts, tls_issuers=args.tls_issuers)), flush=True)
            sleep(args.interval)
    with connect() as connection:
        before = current(connection, args.contest)
        opening, = [act for act in before[1]['acts'] if is_opening(act)]
        acts = qualify(opening, args.artifacts, tls_issuers=args.tls_issuers)
        if args.apply:
            for result in _publish(connection, args.contest, before, acts):
                print(json.dumps(result), flush=True)
        else:
            print(json.dumps(acts, ensure_ascii=False))


if __name__ == '__main__':
    main()
