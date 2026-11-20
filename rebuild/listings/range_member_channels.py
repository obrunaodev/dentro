"""Record reviewed publisher routes against exact range and roster checkpoints."""
from rebuild.institutions.source import canonical, digest
from rebuild.listings.date_range import run_identity, scheduled_window
from rebuild.listings.member_channel_publishers import (
    CNJ_DIRECTORY, CNJ_ROOT, MG_DIRECTORY, MG_PUBLISHER, MG_ROOT, TRF6_PROFILE,
    mg_route_snapshot, trf6_route_snapshot,
)
from rebuild.listings.member_channels import institution_id, record_route_observation
from rebuild.listings.range_store import previous


def _exact_checkpoint(connection, run, task, window, day):
    root, url, profile = task
    saved = previous(connection, run, root['id'], day)
    if saved is None:
        return None
    _, input_digest, _, payload = saved
    expected = (root, url, profile['adapter'], day.isoformat(), [date.isoformat() for date in window])
    actual = tuple(payload[field] for field in ('root', 'root_url', 'adapter', 'day', 'window'))
    if actual != expected or input_digest != digest(canonical([*task, day.isoformat()])):
        raise ValueError('Member route evidence differs from its exact source plan')
    return saved


def _current_roster(saved, profile, bodies):
    from rebuild.listings.range_members import _retained_roster

    payload = saved[3]
    coverage = payload.get('directory_coverage')
    if coverage is None or coverage['url'] != payload['root_url']:
        raise ValueError('Member route current roster unavailable')
    requests = [row for row in payload['requests'] if row.get('parent') is None and row.get('method') == 'GET']
    members = _retained_roster(coverage, requests, profile['directory'], bodies)
    evidence = {'directory_url': coverage['url'], 'directory_sha256': coverage['sha256'],
                'directory_receipt': saved[2], 'member_count': len(members)}
    return members, evidence


def _persist(connection, roster, publisher, snapshot):
    roster_run, root, roster_day, roster_checkpoint = roster
    publisher_run, publisher_root, publisher_day, publisher_checkpoint = publisher
    attempt, _, receipt, _ = publisher_checkpoint
    evidence = snapshot['evidence']
    evidence['publisher_checkpoint'] = {'run_id': publisher_run, 'root_id': publisher_root,
                                        'day': publisher_day.isoformat(), 'attempt': attempt, 'receipt': receipt}
    # The two independent checkpoints can be retried separately. Each pair has its own immutable observation.
    source = '.'.join((snapshot['protocol'], publisher_day.isoformat(), publisher_run, str(attempt)))
    return record_route_observation(connection, roster_run, root, roster_day, roster_checkpoint, source, snapshot,
                                    publisher=publisher)


def refresh_mg_routes(connection, roster_run, roster_task, roster_window, publisher_run, publisher_task,
                      publisher_window, publisher_day, bodies):
    """Enroll uniquely owned MG gazette openings from a current roster and exact publication day."""
    if (roster_task[0]['id'] != MG_ROOT or roster_task[1] != MG_DIRECTORY
            or publisher_task[0]['id'] != MG_PUBLISHER or not roster_window[0] <= publisher_day <= roster_window[1]
            or not publisher_window[0] <= publisher_day <= publisher_window[1]):
        raise ValueError('Unreviewed MG member route plan')
    start = roster_window[0]
    roster = _exact_checkpoint(connection, roster_run, roster_task, roster_window, start)
    publication = _exact_checkpoint(connection, publisher_run, publisher_task, publisher_window, publisher_day)
    if roster is None or publication is None:
        raise ValueError('Member route checkpoints unavailable')
    members, evidence = _current_roster(roster, roster_task[2], bodies)
    snapshot = mg_route_snapshot(members, evidence, publication[3], bodies)
    return _persist(connection, (roster_run, MG_ROOT, start, roster),
                    (publisher_run, MG_PUBLISHER, publisher_day, publication), snapshot)


def refresh_trf6_routes(connection, roster_run, root_task, window, member_run, tasks, bodies, *, roster_bodies=None):
    """Enroll TRF6's publication channel separately from its date coverage."""
    if root_task[0]['id'] != CNJ_ROOT or not root_task[2]['member_discovery'].get('trf6_administrative_notices'):
        return None
    if root_task[1] != CNJ_DIRECTORY:
        raise ValueError('Unreviewed TRF6 member route plan')
    day = window[0]
    roster = _exact_checkpoint(connection, roster_run, root_task, window, day)
    if roster is None:
        raise ValueError('TRF6 route roster checkpoint unavailable')
    members, evidence = _current_roster(roster, root_task[2], bodies if roster_bodies is None else roster_bodies)
    matches = [member for member in members if member['url'] == TRF6_PROFILE]
    if not matches:
        return None
    member, = matches
    identity = institution_id(CNJ_ROOT, member)
    task, = [task for task in tasks if task[0]['id'] == identity and task[1] == member['url']]
    if task[2]['member_source']['directory_receipt'] != roster[2]:
        raise ValueError('TRF6 route member checkpoint uses a different roster')
    saved = _exact_checkpoint(connection, member_run, task, window, day)
    if saved is None:
        return None
    snapshot = trf6_route_snapshot(member, task[2], saved[3], bodies, window, evidence)
    return _persist(connection, (roster_run, CNJ_ROOT, day, roster), (member_run, identity, day, saved), snapshot)


def _scheduled_plan(connection, root, observed):
    key = digest(canonical(['range', root]))
    row = connection.execute('''SELECT coalesce(o.target,s.target)
        FROM public.dentro_iaia_source_recheck_schedule s
        LEFT JOIN public.dentro_iaia_source_recheck_observation o
          ON o.schedule_key=s.schedule_key AND o.observation_day=%s
        WHERE s.schedule_key=%s AND s.kind='range' ''', (observed, key)).fetchone()
    if row is None:
        return None
    target, = row
    task = tuple(target[field] for field in ('root', 'url', 'profile'))
    window, blind = scheduled_window(target, observed)
    return task, window, run_identity([task], window, 'daily-' + observed.isoformat(), blind=blind)


def scheduled_mg_routes(connection, observed, work):
    """Use the two scheduled observations of the same civil day without fetching a second gazette."""
    roster, publication = (_scheduled_plan(connection, root, observed) for root in (MG_ROOT, MG_PUBLISHER))
    if roster is None or publication is None:
        return {'state': 'unavailable', 'reason': 'mg_member_route_schedule_unavailable'}
    roster_task, roster_window, roster_run = roster
    publisher_task, publisher_window, publisher_run = publication
    day = publisher_window[1]
    try:
        for task, window, run, stamp in ((roster_task, roster_window, roster_run, roster_window[0]),
                                         (publisher_task, publisher_window, publisher_run, day)):
            saved = _exact_checkpoint(connection, run, task, window, stamp)
            if saved is None or saved[0] == 1 and saved[3]['state'] in ('blocked', 'partial'):
                return {'state': 'awaiting_counterpart', 'source': task[0]['id']}
        snapshot = refresh_mg_routes(connection, roster_run, roster_task, roster_window, publisher_run,
                                     publisher_task, publisher_window, day, work / 'bodies')
    except (ValueError, OSError) as error:
        return {'state': 'unavailable', 'reason': str(error)[:240]}
    return {'state': snapshot['state'], 'routes': len(snapshot['routes']), 'publication_day': day.isoformat()}
