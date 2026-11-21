"""Derive current role locations from indexed opening and amendment pages."""

import argparse
import json
import re
from uuid import UUID

from rebuild.blind.handoff_html import normalized
from rebuild.catalog.act_delivery import publish_act
from rebuild.events.act_snapshots import _lock
from rebuild.events.act_snapshots_evidence import MAX_ROLE_WORKPLACES, act_key
from rebuild.events.lifecycle_document_scope import is_amendment, is_opening
from rebuild.institutions.source import canonical, digest
from rebuild.listings.dossier_signed_documents import current, documents
from rebuild.listings.range_prior_edital import _confirmed_it, _vocabulary


_ROLE = re.compile(r'(?im)^\s*fun[çc][ãâa]o:\s*([^\n]{2,150})\s*$')
_PLACE = re.compile(r'(?im)^\s*locais? das vagas\s*(?:\(cr\))?\s*:\s*([^\n]{2,240})$')
_CITY = re.compile(r"([a-z][a-z .'-]{1,79})\s*/\s*([a-z]{2})")
_KEEP = re.compile(r'\b(?:os )?demais itens (?:do edital )?permanecem (?:mantidos|inalterados)\b')
_LOCATION_CHANGE = re.compile(r'\b(?:lotacao|locais? (?:das vagas|de trabalho|de exercicio)|'
                              r'localidades? (?:de exercicio|de lotacao)|vagas destinadas ao municipio)\b')


def _locations(text):
    roles = list(_ROLE.finditer(text))
    found = {}
    for index, role in enumerate(roles):
        title = role[1].strip()
        block = text[role.end():roles[index + 1].start() if index + 1 < len(roles) else len(text)]
        places = _PLACE.findall(block)
        if len(places) != 1:
            continue
        cells = re.split(r',\s*|\s+e\s+(?=[a-z][a-z .\'-]+/)', normalized(places[0]).rstrip('.'))
        cities = [_CITY.fullmatch(cell.strip()) for cell in cells]
        if cities and all(cities):
            key = normalized(title)
            if key in found:
                raise ValueError('Repeated opening role title')
            found[key] = (title, {(city[1], city[2].upper()) for city in cities})
    return found


def _amended_roles(text):
    full = normalized(text)
    if not _KEEP.search(full) or 'onde se le:' not in full or 'leia-se:' not in full:
        raise ValueError('Amendment does not prove it leaves other items unchanged')
    # Annex titles describe the original annex, even when the replacement changes only requirements.
    body = '\n'.join(line for line in text.splitlines()
                     if not re.match(r'^(?:no )?anexo\s+[ivxlcdm]+\s*[-–—]', normalized(line)))
    if (_LOCATION_CHANGE.search(normalized(body))
            or re.search(r'\b(?:substitui[cç][ãa]o integral|republica[cç][ãa]o integral|revoga[cç][ãa]o)\b', full)):
        raise ValueError('Amendment may change workplace allocations')
    return {normalized(role[1]) for role in _ROLE.finditer(text)}


def _indexed(connection, contest, generation, act):
    checksum = act['source']['document_digest']
    rows = connection.execute('''WITH pages AS (
        SELECT u.unit,u.state,u.text_content,d.unit_count,
               sum(octet_length(u.text_content)) OVER () AS bytes
        FROM public.dentro_iaia_dossier_extraction_document d
        JOIN public.dentro_iaia_dossier_extraction_unit u USING(content_digest)
        WHERE d.content_digest=%s AND EXISTS (
            SELECT 1 FROM public.dentro_iaia_dossier_inventory_origin o
            WHERE (o.contest_id,o.generation,o.source_url,o.content_digest)=(%s,%s,%s,d.content_digest)
        )
    ) SELECT unit,state,text_content,unit_count FROM pages
      WHERE coalesce(bytes,0)<=2000000 ORDER BY unit''', (checksum, contest, generation, act['source']['url'])).fetchall()
    if not rows or len(rows) != rows[0][3] or any(state not in ('indexed', 'blank') for _, state, _, _ in rows):
        raise ValueError('Signed document has unresolved extraction pages: ' + checksum)
    return '\n'.join(text for _, state, text, _ in rows if state == 'indexed')


def _findings(connection, opening, amendments):
    roles = _locations(opening)
    changed = set().union(*(_amended_roles(text) for text in amendments))
    vocabulary, _ = _vocabulary()
    geography = connection.execute('''SELECT city.name,uf.abbreviation,city.ibge_code
        FROM public.dentro_iaia_geography city JOIN public.dentro_iaia_geography uf
          ON uf.geography_id=city.parent_id WHERE city.level='locality' AND uf.level='uf' ''').fetchall()
    names = {}
    for name, abbr, code in geography:
        names.setdefault((normalized(name), abbr), set()).add(code)
    facts = []
    for key, (title, places) in roles.items():
        if key in changed or any(len(names.get(place, ())) != 1 for place in places):
            continue
        it_role = _confirmed_it(title, None, vocabulary)
        facts.extend({'code': 'title-' + digest(key.encode()), 'title': title, 'city':next(iter(names[place])),
                      'it':it_role} for place in sorted(places))
    return facts


def reconcile(connection, contest, *, apply=False):
    """Build facts only when every known amendment was validated against the same signed revision."""
    generation, snapshot = current(connection, contest)
    signed = documents(snapshot)
    openings = [act for act in snapshot['acts'] if is_opening(act)]
    amendments = [act for act in snapshot['acts'] if is_amendment(act)]
    if len(openings) != 1 or any(act not in signed for act in openings + amendments):
        raise ValueError('Expected one signed PDF opening and a complete signed amendment set')
    sources = [_indexed(connection, contest, generation, act) for act in openings + amendments]
    facts = _findings(connection, sources[0], sources[1:])
    if not 1 <= len(facts) <= MAX_ROLE_WORKPLACES:
        raise ValueError('No bounded role workplace findings')
    result = {'role_workplaces':facts, 'documents':len(sources)}
    if not apply:
        return result
    target = (amendments or openings)[-1]
    facts_by_act = {**target['facts'], 'workplace_cities':sorted({row['city'] for row in facts}),
                    'role_workplaces':facts, 'role_workplace_evidence':digest(canonical(
                        [(act_key(act['identity']),act['source']['document_digest'],digest(text.encode()))
                         for act, text in zip(openings + amendments, sources, strict=True)]))}
    if any(row['it'] for row in facts):
        facts_by_act['it_status'] = 'eligible'
    with connection.transaction():
        for key in sorted({act_key(target['identity']), *(act_key(ref) for ref in target['references'])}):
            _lock(connection, key)
        _lock(connection, str(contest))
        if current(connection, contest, lock=True) != (generation, snapshot):
            raise ValueError('Dossier changed during role assessment')
        published = publish_act(connection, {**target, 'facts':facts_by_act}, contest_id=contest)
        if published['status'] == 'queued':
            next_generation, _ = current(connection, contest)
            # Publishing facts leaves the signed document locators unchanged.
            connection.execute('''INSERT INTO public.dentro_iaia_dossier_inventory_origin
                SELECT contest_id,%s,attempt,source_url,content_digest
                FROM public.dentro_iaia_dossier_inventory_origin
                WHERE contest_id=%s AND generation=%s AND content_digest=ANY(%s)
                ON CONFLICT DO NOTHING''', (next_generation, contest, generation,
                [act['source']['document_digest'] for act in openings + amendments]))
    return {**result, 'publication':published}


def main():
    """Evaluate or publish one dossier using the normal signed outbox."""
    from rebuild.listings.runner import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('contest', type=UUID)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    with connect() as connection:
        print(json.dumps(reconcile(connection, args.contest, apply=args.apply), ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
