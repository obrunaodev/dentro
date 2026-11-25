"""Check a derived reader's membership against its enrolled parent's immutable roster."""

from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import canonical, digest
from rebuild.listings.member_channels import institution_id
from rebuild.listings.reader_intake import enrolled_target


def _member(target, roster, receipt, child_id, payload):
    root_id = target['root']['id']
    context = payload.get('member_source', {})
    coverage = roster.get('directory_coverage')
    if not coverage or not target['profile'].get('member_discovery'):
        return False
    matches = [member for member in coverage['members'] if institution_id(root_id, member) == child_id]
    if len(matches) != 1:
        return False
    member, = matches
    return (payload['root_url'] == canonical_url(member['url']) and context == {
        'directory_root': root_id, 'directory_url': coverage['url'], 'directory_sha256': coverage['sha256'],
        'directory_receipt': receipt, 'member_url': member['url'], 'member_name': member['name']})


def _gallery(target, roster, receipt, child_id, payload):
    collection = roster.get('gallery_roster')
    gallery = payload.get('gallery', {})
    if not collection or target['profile'].get('active_index_family') != 'mg':
        return False
    url = gallery.get('url')
    titles = [title for title, member_url in collection['candidates'] if member_url == url]
    return (titles and child_id == 'mg-gallery-' + digest(canonical([target['root']['id'], url]))
            and payload['root_url'] == target['url'] and gallery.get('titles') == titles
            and gallery.get('archive_url') == collection['url'] and gallery.get('archive_sha256') == collection['sha256']
            and gallery.get('institution_scope') == target['profile']['institution_scope']
            and gallery.get('roster_receipt') == receipt)


def verified_parent(connection, parent, child_id, day, payload):
    """Seal a child as a discovery lead only when its current scheduled parent lists that child."""
    from rebuild.listings.range_store import _lookup

    run_id, root_id = parent
    found = _lookup(connection, run_id, root_id, day)
    # The directory traversal also retains the first attempt when a blocked retry has no roster.
    if (found and found[0] == 2 and found[3]['state'] == 'blocked'
            and found[3].get('directory_coverage') is None and 'member_source' in payload):
        found = _lookup(connection, run_id, root_id, day, 1)
    if found is None:
        raise ValueError('Derived reader has no stored parent roster')
    attempt, inputs, receipt, roster = found
    target = enrolled_target(connection, root_id, day, inputs, roster)
    if target is None:
        return None
    expected_root = {**target['root'], 'id': child_id, 'kind': 'institution_portal'}
    if (payload.get('root') != expected_root or payload.get('window') != roster['window']
            or payload.get('adapter') != 'portal' or payload.get('day') != day.isoformat()
            or not (_member(target, roster, receipt, child_id, payload)
                    or _gallery(target, roster, receipt, child_id, payload))):
        raise ValueError('Derived reader is outside the verified parent roster')
    return {'run_id': run_id, 'root_id': root_id, 'day': day.isoformat(),
            'attempt': attempt, 'receipt_digest': receipt}
