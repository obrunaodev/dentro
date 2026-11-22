"""Bounded institution-directory navigation independent of any known event identity."""
import re
from urllib.parse import urlsplit
from rebuild.blind.handoff_html import normalized

NAVIGATION = r'^(?:folder\s+)?(?:concursos?\b|processos? seletivos?\b|trabalhe\b|unidades de ensino\b|departamentos?\b|instituto\b|faculdade\b|escola\b)'


def event_heading(parser):
    """Recognize a verified recruitment page that serves as its own event root."""
    headings = set()
    for node in parser.nodes:
        if node['tag'] not in ('h1','h2','h3'):
            continue
        title = normalized(' '.join(node['text']))
        if (re.search(r'\bconcurso\b',title) and re.search(r'\bedital\s+n[ºo.°]*\s*\d+/20\d\d\b',title)
                and not re.search(r'\b(?:retificacao|resultado|convocacao|processo seletivo)\b',title)):
            headings.add(title)
    return len(headings) == 1


def directory_edge(row, task, target, window):
    """Learn event identity only from an institution's own outgoing publication row."""
    if task['event'] or target['kind'] not in ('institution', 'organizer'):
        return None
    context = normalized(row['caption'] + ' ' + row['href'])
    identities = {str(int(number.replace('.', ''))) + '/' + year for number, year in
                  re.findall(r'edital(?:\s+n[ºo°.]*)?\s*([\d.]+)\s*/\s*(\d{4})', normalized(row['caption']))}
    if identities and re.search(r'\.pdf(?:[?#]|$)', row['href'], re.I):
        return None
    if identities:
        return {'date': None, 'event': True, 'kind': 'event',
                'editions': sorted(identities)}
    if target['kind'] == 'organizer':
        # Delegation is an institution-owned concurso paragraph with its issuer
        # token in the event URL; an organizer index cannot establish identity.
        issuer = next(part for part in urlsplit(task['url']).hostname.split('.') if part != 'www')
        if ('concurso' in normalized(row['row']) and issuer in context
                and re.search(r'(?<!\d)(?:19|20)\d{2}(?!\d)', context)):
            return {'date': None, 'event': True, 'kind': 'event', 'editions': []}
        return None
    if re.search(NAVIGATION, normalized(row['caption']).lstrip('• ')):
        return {'date': None, 'event': False, 'kind': 'navigation'}
    return None


def frontier_priority(task, window):
    """Favor current-year events, then directory fanout, retaining older event work."""
    editions = task.get('terms', {}).get('editions', set())
    current = any(edition.endswith('/' + window[0][:4]) for edition in editions)
    return 0 if task['event'] and (current or not editions) else 2 if task['event'] else 1
