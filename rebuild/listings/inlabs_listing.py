"""The DOU Section 3 daily listing built from INLABS, for days the DOU site no longer serves to Dentro.

Since 2026-11-26 the DOU site refuses the portal listing walk (range_dou), so no portal rows exist for those days.
When the INLABS reader completes a day, this module writes one checkpoint (root federal-inlabs-listing, adapter
dou_inlabs) whose rows are re-derived from the retained Section 3 file: replaying that file must give back the
same rows. Rows carry the INLABS identity (inlabs-<idMateria>), never a portal ID or article address, which INLABS
does not publish. See docs/specs/dentro-rebuild/dou-inlabs-listing.md.
"""
from datetime import date

from psycopg.types.json import Jsonb

from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.listings import range_inlabs

ROOT = 'federal-inlabs-listing'
ADAPTER = 'dou_inlabs'
SECTION = 'DO3'
PREFIX = 'inlabs-'
# The portal-compatible page-viewer address for one printed Section 3 page (official_wire._source uses it too).
VIEWER = ('https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess'
          '&data={day:%d}%2F{day:%m}%2F{day:%Y}&jornal=530&pagina={page}')


def viewer_url(day, page):
    return VIEWER.format(day=day, page=page)


def rows(raw, day, receipt):
    """The listing rows of one retained Section 3 file, in idMateria order."""
    acts, _ = range_inlabs.parse(raw, day, SECTION)
    return [{'publication_id': PREFIX + act.id_materia, 'id_materia': act.id_materia, 'section': SECTION,
             'date': day.isoformat(), 'title': ' '.join(act.heading.split()), 'publication_type': act.art_type,
             'issuer': act.issuer, 'excerpt': ' '.join(act.text.split())[:range_inlabs.LEAD],
             'locator': {'edition_number': act.edition, 'page': str(act.pages[0]), 'pages': list(act.pages)},
             'url': viewer_url(day, act.pages[0]), 'listing_url': receipt['url']} for act in acts]


def identity(day):
    """The run and input identity of one day's listing; one checkpoint per day, attempt 1."""
    return digest(canonical([ROOT, day.isoformat()]))


def record(connection, bodies, day):
    """Write the day's listing once its INLABS day is complete; return the row count, or None if not due."""
    boundary(connection)
    found = connection.execute('''SELECT d.state, s.zip_digest, s.receipt FROM public.dentro_iaia_inlabs_day d
        LEFT JOIN public.dentro_iaia_inlabs_section s
          ON s.publication_day = d.publication_day AND s.section = %s AND s.state = 'stored'
        WHERE d.publication_day = %s''', (SECTION, day)).fetchone()
    if found is None or found[0] != 'complete':
        return None
    run = identity(day)
    if connection.execute('''SELECT 1 FROM public.dentro_iaia_date_range_checkpoint
            WHERE run_id=%s AND root_id=%s AND publication_day=%s''', (run, ROOT, day)).fetchone():
        return None
    _, zip_digest, receipt = found
    sections, publications = [], []
    if zip_digest:
        raw = (bodies / zip_digest).read_bytes()
        if digest(raw) != zip_digest:
            raise ValueError('Stored INLABS section differs from its digest')
        publications = rows(raw, day, receipt)
        sections = [{'section': SECTION, 'sha256': zip_digest, 'url': receipt['url'], 'bytes': receipt['bytes'],
                     'retrieved_at': receipt['retrieved_at']}]
    # A complete day without a Section 3 file is an empty, checked listing (INLABS published no Section 3).
    payload = {'root': {'id': ROOT, 'kind': 'inlabs_listing'}, 'adapter': ADAPTER, 'day': day.isoformat(),
               'state': 'checked', 'sections': sections, 'publications': publications, 'gaps': []}
    with connection.transaction():
        connection.execute('''INSERT INTO public.dentro_iaia_date_range_checkpoint
            (run_id, root_id, publication_day, attempt, input_digest, receipt_digest, payload)
            VALUES (%s, %s, %s, 1, %s, %s, %s) ON CONFLICT DO NOTHING''',
            (run, ROOT, day, digest(canonical([ROOT, day.isoformat(), zip_digest])), digest(canonical(payload)),
             Jsonb(payload)))
    return len(publications)


def replay(payload, bodies):
    """Re-derive the listing from its retained file; return its rows by publication_id or raise if they differ."""
    if type(payload) is not dict or payload.get('adapter') != ADAPTER or type(payload.get('sections')) is not list:
        raise ValueError('An INLABS listing checkpoint is required')
    day = date.fromisoformat(payload['day'])
    derived = []
    for section in payload['sections']:
        path = bodies / section['sha256']
        if not path.exists():
            raise FileNotFoundError(f'INLABS section file {section["sha256"]} is not retained')
        raw = path.read_bytes()
        if digest(raw) != section['sha256'] or section['section'] != SECTION:
            raise ValueError('Retained INLABS section differs from its listing')
        derived += rows(raw, day, section)
    if derived != payload['publications']:
        raise ValueError('INLABS listing differs from its retained section file')
    return {row['publication_id']: row for row in derived}
