"""Read bounded, explicitly located ranges of an immutable declared HTML body."""
import json
import re

from collectors.banks import normalized
from .ingestion_html import current_html_projection
from .ingestion_storage import identity


def html_fact_ranges(db, association):
    """Return logical text ranges; their ordinal is storage order, never a PDF page number."""
    target = json.loads(association['desired_input'])
    row = db.execute('SELECT payload FROM resource_semantics WHERE resource_key=? AND generation=?',
                     (association['resource_key'], target['semantic_generation'])).fetchone()
    projection = json.loads(row['payload']) if row is not None else None
    if not current_html_projection(projection) or association['unit_key'] != 'whole':
        raise ValueError('HTML facts require a current owned declared body')
    text = projection['text']
    if not isinstance(text, str) or not 1 <= len(text) <= 10 * 1024 * 1024:
        raise ValueError('Invalid declared HTML fact text')
    fingerprint = identity(projection)
    from .ingestion_events import _event_scope
    limited = any(_event_scope(line, [])[0] != 'all' for line in text.splitlines() if line.strip())
    workspace = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (association['workspace_id'],)).fetchone()
    notice = json.loads(workspace['payload']).get('notice_id') if workspace is not None else None
    folded = normalized(text)
    mentions, unbound = set(), False
    for match in re.finditer(r'\b(?:edital|editais)\s*(?:n[.oº° ]*)?(\d+)\b', folded):
        year = re.match(r'\s*/\s*((?:19|20)\d{2})\b', folded[match.end():])
        if year is None:
            unbound = True
        else:
            mentions.add(f'{int(match[1])}/{year[1]}')
    # Ownership of a web body does not make its historical notices acts of
    # the current edition. Retain those proposals without applying their scope.
    foreign = unbound or bool(mentions) and (notice is None or mentions != {notice})
    token = identity({'projection': fingerprint, 'notice_id': notice})
    ranges, start, end = [], 0, 0
    for line in text.splitlines(keepends=True):
        if len(line) > 200000:
            raise ValueError('HTML fact paragraph exceeds the bounded text limit')
        if end > start and end + len(line) - start > 32000:
            ranges.append((start, end))
            start = end
        end += len(line)
    if end > start:
        ranges.append((start, end))
    return [{'page': index, 'text': text[first:last], '_stage': 'html', '_continuation_context': token,
             '_html_limited_scope': limited, '_html_foreign_act': foreign, '_html_locator': {'kind': 'declared_html_text_range',
             'selector': projection['selector'], 'projection_sha256': fingerprint, 'first_char': first, 'last_char': last}}
            for index, (first, last) in enumerate(ranges, 1)]


def pending_html_facts(db, repo, association, policy, context):
    """Select at most eight missing ranges without reparsing or extracting the original document."""
    ranges = html_fact_ranges(db, association)
    rows = db.execute('''SELECT page,''' + repo._json_field(db, 'payload', 'fact_context', 'fingerprint')
        + ' AS context_key,' + repo._json_field(db, 'payload', 'continuation_context') + ''' AS token
        FROM ingestion_page_facts WHERE association_id=? AND generation=? AND stage='html' AND policy_version=?
        AND page>=1 AND page<=?''', (association['id'], association['desired_generation'], policy, len(ranges))).fetchall()
    retained = {row['page']: row for row in rows}
    pending = []
    for unit in ranges:
        fact = retained.get(unit['page'])
        if fact is None or fact['context_key'] != context or fact['token'] != unit['_continuation_context']:
            pending.append(unit)
            if len(pending) == 8:
                break
    return pending
