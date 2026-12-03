"""Link each DOU listing row (its portal publication ID) to the one INLABS act it is, or record why not.

The DOU listing and the INLABS XML come from the same editorial system and share the date, section, edition,
printed page, heading, type and issuer of each act. A row is linked only when exactly one act matches, trying
the heading, then the type and issuer, then the listing excerpt against the act's opening words; otherwise it
stays ambiguous or unmatched. Step I2 of docs/specs/dentro-rebuild/dou-inlabs-reader.md.
"""
from collections import Counter

from rebuild.core.encoding import digest
from rebuild.core.text import normalized
from rebuild.institutions.sync import boundary
from rebuild.listings.daily_dou_page_scope import tokens

EXCERPT_WORDS = 20


def listing_rows(connection, day):
    """Every DOU listing row stored for one day, newest checkpoint first, one per publication ID."""
    boundary(connection)
    rows = {}
    for (publications,) in connection.execute('''SELECT payload->'publications'
            FROM public.dentro_iaia_date_range_checkpoint
            WHERE publication_day=%s AND payload->>'adapter'='dou' ORDER BY recorded_at DESC''', (day,)):
        for row in publications or ():
            if isinstance(row, dict) and isinstance(row.get('publication_id'), str):
                rows.setdefault(row['publication_id'], row)
    return list(rows.values())


def day_acts(connection, day):
    boundary(connection)
    columns = ('section', 'id_materia', 'edition', 'pages', 'art_type', 'issuer', 'heading', 'lead')
    return [dict(zip(columns, row)) for row in connection.execute(
        f'SELECT {", ".join(columns)} FROM public.dentro_iaia_inlabs_act WHERE publication_day=%s', (day,))]


def match(row, acts):
    """Return (state, method, act, candidates) for one listing row among one day's acts."""
    # Listing sections look like DO3 or DO1_EXTRA_A and INLABS's like DO3 or DO1E; the edition (221 or 221-A)
    # tells regular and extra editions apart, so the section family is enough.
    family, locator = (row.get('section') or '')[:3], row.get('locator') or {}
    edition, page = locator.get('edition_number'), str(locator.get('page') or '')
    issue = [act for act in acts if act['section'][:3] == family and act['edition'] == edition]
    same = [act for act in issue if str(act['pages'][0]) == page]
    if not same and page.isdigit():
        same = [act for act in issue if int(page) in act['pages']]
    title = normalized(row.get('title') or '')
    by_heading = [act for act in same if title and normalized(act['heading'] or '') == title]
    if len(by_heading) == 1:
        return 'linked', 'heading', by_heading[0], len(same)
    issuer = normalized(row.get('issuer') or '')
    by_type = [act for act in same if act['art_type'] == row.get('publication_type')
               and issuer and normalized(act['issuer'] or '') == issuer]
    if len(by_type) == 1:
        return 'linked', 'type_issuer', by_type[0], len(same)
    lead = tokens(row.get('excerpt') or '')[:EXCERPT_WORDS]
    by_excerpt = [act for act in (by_heading or same) if lead and tokens(act['lead'] or '')[:len(lead)] == lead]
    if len(by_excerpt) == 1:
        return 'linked', 'excerpt', by_excerpt[0], len(same)
    # Acts of one issuer can open with the same twenty words (two addenda of UFC, both titled "EDITAL DE 18 DE
    # NOVEMBRO DE 2026", on page 49 of 2026-11-19). The whole excerpt then tells them apart, without its last word,
    # which the portal can cut.
    whole = tokens(row.get('excerpt') or '')[:-1]
    by_whole = [act for act in by_excerpt if len(whole) > EXCERPT_WORDS
                and tokens(act['lead'] or '')[:len(whole)] == whole]
    if len(by_excerpt) > 1 and len(by_whole) == 1:
        return 'linked', 'excerpt', by_whole[0], len(same)
    return ('ambiguous' if same else 'unmatched'), None, None, len(same)


def decide(rows, acts, taken=None):
    """Return {publication_id: (state, method, act, candidates)}; one act can be one publication only."""
    taken = taken or {}
    results = {row['publication_id']: match(row, acts) for row in rows}
    claims = Counter((act['section'], act['id_materia']) for state, _, act, _ in results.values() if state == 'linked')
    decided = {}
    for publication, (state, method, act, candidates) in results.items():
        if state == 'linked':
            key = (act['section'], act['id_materia'])
            # A second claim on one act, in this run or by an earlier link, makes the row ambiguous.
            if claims[key] > 1 or taken.get(key, publication) != publication:
                state, method, act = 'ambiguous', None, None
        decided[publication] = (state, method, act, candidates)
    return decided


def link_day(connection, day):
    """Link one day's listing rows to its INLABS acts; a linked row is final. Returns the count per state."""
    acts = day_acts(connection, day)
    if not acts:
        return {}
    rows = listing_rows(connection, day)
    taken = {(section, identity): publication for publication, section, identity in connection.execute(
        '''SELECT publication_id, section, id_materia FROM public.dentro_iaia_inlabs_link
           WHERE publication_day=%s AND state='linked' ''', (day,))}
    with connection.transaction():
        for publication, (state, method, act, candidates) in decide(rows, acts, taken).items():
            section, identity = (act['section'], act['id_materia']) if act else (None, None)
            connection.execute('''INSERT INTO public.dentro_iaia_inlabs_link
                    (publication_day, publication_id, state, method, section, id_materia, candidates)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (publication_day, publication_id) DO UPDATE SET state=EXCLUDED.state,
                    method=EXCLUDED.method, section=EXCLUDED.section, id_materia=EXCLUDED.id_materia,
                    candidates=EXCLUDED.candidates, attempts=dentro_iaia_inlabs_link.attempts + 1,
                    checked_at=clock_timestamp()
                WHERE dentro_iaia_inlabs_link.state <> 'linked' ''',
                (day, publication, state, method, section, identity, candidates))
    return dict(connection.execute('''SELECT state, count(*) FROM public.dentro_iaia_inlabs_link
        WHERE publication_day=%s GROUP BY state''', (day,)).fetchall())


# INLABS keeps about four months; an older day can only come from elsewhere.
WINDOW_DAYS = 120


def lookup(connection, bodies, day, publication_id, *, today):
    """Return ('linked', source), ('pending', reason) or ('unlinked', reason) for one listed DOU publication.

    'pending' means INLABS may still provide the act (its day is not complete, or the row is not linked yet);
    'unlinked' means it will not: the day is complete and the row stayed ambiguous or unmatched, or the day is
    outside INLABS's window. The source carries the stored section bytes, re-checked against their digest.
    """
    boundary(connection)
    row = connection.execute('''SELECT l.state, l.section, l.id_materia, s.zip_digest, s.receipt, d.state
        FROM public.dentro_iaia_inlabs_day d
        LEFT JOIN public.dentro_iaia_inlabs_link l ON l.publication_day = d.publication_day AND l.publication_id = %s
        LEFT JOIN public.dentro_iaia_inlabs_section s
            ON s.publication_day = l.publication_day AND s.section = l.section AND s.state = 'stored'
        WHERE d.publication_day = %s''', (publication_id, day)).fetchone()
    link, section, identity, zip_digest, receipt, day_state = row or (None,) * 6
    if link == 'linked' and zip_digest:
        raw = (bodies / zip_digest).read_bytes()
        if digest(raw) != zip_digest:
            raise ValueError('Stored INLABS section differs from its digest')
        return 'linked', {'raw': raw, 'sha256': zip_digest, 'section': section, 'id_materia': identity,
                          'url': receipt['url'], 'retrieved_at': receipt['retrieved_at']}
    if (today - day).days > WINDOW_DAYS:
        return 'unlinked', 'outside the INLABS window'
    if day_state == 'complete' and link in ('ambiguous', 'unmatched'):
        return 'unlinked', f'INLABS link is {link}'
    return 'pending', f'INLABS day {day_state or "not read"}, link {link or "not attempted"}'
