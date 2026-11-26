"""Resolve public retained documents through current contest evidence on iaia."""

from wire import digest
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.events.lifecycle_document_scope import is_opening, is_original_document

PAGE_SIZE = 30

# A newer inventory attempt supersedes the previous observation, including when its
# downloads are still pending. An old attachment must never appear as the new version.
CURRENT_DOCUMENTS = """WITH authority AS (
    SELECT q.contest_id,q.generation,q.state,s.snapshot FROM public.dentro_iaia_dossier_queue q
    JOIN public.dentro_iaia_official_act_snapshot s ON (s.contest_id,s.revision)=(q.contest_id,q.act_revision)
    WHERE q.contest_id=%s AND NOT EXISTS (SELECT FROM public.dentro_iaia_official_act_snapshot n
      WHERE n.contest_id=s.contest_id AND n.revision>s.revision)
), observation AS (
    SELECT a.*, (SELECT max(scan.observation) FROM public.dentro_iaia_dossier_inventory_scan scan
      WHERE (scan.contest_id,scan.generation)=(a.contest_id,a.generation)) AS observation FROM authority a
), items AS (
    SELECT i.* FROM observation a JOIN public.dentro_iaia_dossier_inventory_attachment i
      USING (contest_id,generation,observation) WHERE a.state='event_resolved'
), acquired AS (
    SELECT i.source_url,i.content_digest,min(i.listing->>'title') AS title,min(i.listing->>'format') AS format,
      encode(sha256(convert_to(i.source_url,'UTF8') || decode(i.content_digest,'hex')),'hex') AS id
    FROM items i WHERE i.state='acquired' AND NOT EXISTS (SELECT FROM items other WHERE other.source_url=i.source_url
          AND (other.state<>'acquired' OR other.content_digest<>i.content_digest))
    GROUP BY i.source_url,i.content_digest
)"""

_ATTACHMENTS = """SELECT a.id,a.content_digest,a.title,a.source_url,coalesce(d.format,a.format,'bin'),b.byte_count,true
    FROM acquired a JOIN public.dentro_iaia_dossier_body b USING (content_digest)
    LEFT JOIN public.dentro_iaia_dossier_extraction_document d USING (content_digest)"""
_FIELDS = ('id','digest','title','source_url','format','size','via_event')


def readable(act):
    """Recognize signed openings and amendments independently of the publisher or stage."""
    return is_original_document(act)


def event_opening(snapshot):
    """Select the unique event opening or its explicitly corrected Diário locator."""
    openings = [item for item in snapshot['acts'] if is_opening(item)]
    corrections = [item for item in openings if 'corrects_dou_locator' in item.get('facts', {})]
    selected = corrections if len(corrections) == 1 else openings
    return selected[0] if len(selected) == 1 else None


def _event_for_opening(connection, contest, act):
    if not is_opening(act):
        return False
    row = connection.execute(CURRENT_DOCUMENTS + ' SELECT snapshot FROM authority', (contest,)).fetchone()
    current = event_opening(row[0]) if row else None
    return current is not None and current['identity'] == act['identity']


def attachment_page(connection, contest, act, page):
    """List verified event documents for the canonical opening, plus a pagination sentinel."""
    if type(page) is not int or not 1 <= page <= 10000:
        raise ValueError('Invalid attachment page')
    if not _event_for_opening(connection, contest, act):
        return []
    source = act['source']
    rows = connection.execute(CURRENT_DOCUMENTS + _ATTACHMENTS + """
        WHERE (a.source_url,a.content_digest)<>(%s,%s) ORDER BY a.source_url,a.content_digest LIMIT %s OFFSET %s""",
        (contest,source['url'],source['document_digest'],PAGE_SIZE+1,(page-1)*PAGE_SIZE)).fetchall()
    return [dict(zip(_FIELDS,row)) for row in rows]


def select_document(connection, contest, act, attachment=''):
    """Resolve a signed primary or a specific verified attachment within this contest."""
    if not readable(act):
        return None
    source = act['source']
    if attachment:
        if not _event_for_opening(connection, contest, act):
            return None
        row = connection.execute(CURRENT_DOCUMENTS + _ATTACHMENTS + ' WHERE a.id=%s', (contest,attachment)).fetchone()
    else:
        row = connection.execute(CURRENT_DOCUMENTS + """
            SELECT '',b.content_digest,%s::text,%s::text,coalesce(d.format,a.format,'bin'),b.byte_count,a.id IS NOT NULL
            FROM public.dentro_iaia_dossier_body b
            LEFT JOIN public.dentro_iaia_dossier_extraction_document d USING (content_digest)
            LEFT JOIN acquired a ON a.source_url=%s AND a.content_digest=b.content_digest
            WHERE b.content_digest=%s AND (a.id IS NOT NULL OR EXISTS (
                SELECT FROM public.dentro_iaia_original_acquisition proof WHERE proof.contest_id=%s
                AND proof.source_url=%s AND proof.content_digest=b.content_digest AND proof.state='archived')
                OR EXISTS (SELECT FROM public.dentro_iaia_dossier_inventory_origin o
                WHERE o.contest_id=%s
                  AND o.source_url=%s AND o.content_digest=b.content_digest))
              AND NOT EXISTS (SELECT FROM items i WHERE i.source_url=%s
                AND (i.state<>'acquired' OR i.content_digest<>b.content_digest))""",
            (contest,act['identity']['identifier'],source['url'],source['url'],source['document_digest'],
             contest,source['url'],contest,source['url'],source['url'])).fetchone()
    return dict(zip(_FIELDS,row)) if row else None


def current_act(connection, query):
    """Require identical act identity, source bytes and optional signed locator at both peers."""
    row = connection.execute("""SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
        WHERE contest_id=%s ORDER BY revision DESC LIMIT 1""", (query['contest'],)).fetchone()
    if row and ('revision' not in query or query['revision'] == row[0]['revision']):
        for act in row[0]['acts']:
            if (readable(act) and act_key(act['identity']) == query['act']
                    and act['source']['document_digest'] == query['digest']
                    and ('locator' not in query or digest(act['source']['url']) == query['locator'])):
                return act
    return None


def page_text(connection, checksum, page):
    """Read only literal-verified indexed text or the exact pending/blank state."""
    row = connection.execute("""SELECT d.unit_count,u.state,
        CASE WHEN u.state='indexed' AND u.decision->'literal_verified'='true'::jsonb THEN u.text_content END
        FROM public.dentro_iaia_dossier_extraction_document d LEFT JOIN public.dentro_iaia_dossier_extraction_unit u
          ON (u.content_digest,u.unit)=(d.content_digest,%s) WHERE d.content_digest=%s""", (page,checksum)).fetchone()
    if row is None:
        return 'pending', 0, b''
    total, state, text = row
    if text is not None:
        return 'indexed', total, text.encode('utf-8')
    return ('blank' if state == 'blank' else 'pending'), total or 0, b''
