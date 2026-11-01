"""Recover publisher metadata from stored official provenance, never from a user's profile."""
import json
from urllib.parse import urlsplit


def recover_publication_context(repo, observation):
    """Attach one unambiguous registry definition and retain the recovery evidence."""
    if not isinstance(observation, dict) or not isinstance(observation.get('url'), str):
        raise ValueError('Invalid publication context')
    if observation.get('source_definition'):
        return observation
    parsed = urlsplit(observation['url'])
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('Invalid publication provenance URL')
    prefixes = [scheme + '://' + parsed.hostname for scheme in ('https', 'http')]
    with repo.connection() as db:
        rows = db.execute('''SELECT payload FROM registry_sources WHERE authority_status IN ('approved','seeded')
            AND (url LIKE ? OR url LIKE ?) LIMIT 100''', tuple(prefix + '%' for prefix in prefixes)).fetchall()
    candidates = []
    for row in rows:
        entry = json.loads(row['payload'])
        source = urlsplit(entry['url'])
        path = source.path.rstrip('/')
        if (source.hostname == parsed.hostname and (not path or parsed.path == path or parsed.path.startswith(path + '/'))
                and isinstance(entry.get('definition'), dict)):
            candidates.append(entry)
    if candidates:
        longest = max(len(urlsplit(entry['url']).path.rstrip('/')) for entry in candidates)
        candidates = [entry for entry in candidates if len(urlsplit(entry['url']).path.rstrip('/')) == longest]
    scopes = {(entry['jurisdiction'], entry['branch'], json.dumps(entry['geography'], sort_keys=True)) for entry in candidates}
    if len(scopes) != 1:
        return {**observation, 'context_recovery': {'status': 'unresolved',
                'reason': 'No unambiguous registered publisher matches this publication URL.'}}
    selected = sorted(candidates, key=lambda entry: entry['id'])[0]
    return {**observation, 'source_definition': selected['definition'],
            'context_recovery': {'status': 'recovered', 'registry_id': selected['id'],
                                 'publisher_url': selected['url'], 'provenance_url': selected['provenance_url']}}
