"""Recognize two publisher-provided formats of an already signed municipal act."""

from dataclasses import asdict, is_dataclass

from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical, digest
from rebuild.listings import reader_act_evidence, reader_intake, source_ciga
from rebuild.listings.range_http import Response
from rebuild.listings.range_handoff import _body


def _same_decision(first, second):
    if type(first) is not type(second):
        return False
    decisions = (asdict(value) if is_dataclass(value) else dict(value) for value in (first,second))
    left, right = decisions
    left.pop('source')
    right.pop('source')
    return left == right


def _card_forms(card, original, rendered):
    forms = {(kind,url) for kind,url,page in source_ciga._pdf_links(card) if page is None}
    return forms == {('publisher_original_pdf',original),('publisher_rendered_pdf',rendered)}


def prefer_signed_pdf(db, root_id, day, inputs, lead, decision, directory, target):
    """Use a signed PDF only when the same official card and both complete readers establish one act."""
    if lead.get('kind') != 'ciga_open_data' or not lead.get('original_url'):
        return decision
    # Probe the specific issuer/day index. Never search all payloads by file hash.
    records = db.execute('''SELECT p.payload,p.receipt_digest,off.pos
        FROM public.dentro_iaia_date_range_checkpoint p
        JOIN public.dentro_iaia_official_act_intake i USING(run_id,root_id,publication_day,attempt)
        JOIN public.dentro_iaia_official_act_outbox o ON o.sequence=i.lifecycle_sequence
        JOIN public.dentro_iaia_official_act_snapshot s ON (s.contest_id,s.revision)=(o.contest_id,o.revision)
        CROSS JOIN LATERAL (SELECT i.ordinal-coalesce(sum(jsonb_array_length(p.payload->k)),0)::int AS pos
                            FROM unnest(%s::text[]) AS prefix(k)) off
        CROSS JOIN LATERAL (SELECT p.payload->'publications'->((p.payload->'reader_publications'->>off.pos)::int) AS doc) ref
        WHERE p.root_id=%s AND p.publication_day=%s AND p.input_digest=%s AND off.pos>=0
          AND i.state='delivered_to_outbox' AND p.payload->'publications' @> %s AND ref.doc->>'url'=%s
          AND s.snapshot->'acts' @> jsonb_build_array(jsonb_build_object('source',
                                      jsonb_build_object('document_digest',ref.doc->>'doc_sha256')))
        ORDER BY p.recorded_at DESC LIMIT 9''',
        (list(reader_intake.TYPED),root_id,day,inputs,Jsonb([dict(kind='ciga_original',url=lead['url'])]),lead['url'])).fetchall()
    if not records:
        return decision
    if len(records)>8:
        raise ValueError('Multiple retained municipal PDF versions require bounded reconciliation')
    originals = {}
    for payload,checksum,ordinal in records:
        original = reader_intake.publication(payload,ordinal)
        if original['kind'] != 'ciga_original' or original['pdf_kind']!='publisher_original_pdf':
            continue
        if digest(canonical(payload))!=checksum:
            raise ValueError('Municipal PDF companion checkpoint checksum differs')
        key = original['act_sha256'], original['doc_sha256'], original['resolved_original_url']
        originals.setdefault(key,(payload,original))
    if not originals:
        return decision
    if len(originals)!=1:
        raise ValueError('The official card or published municipal PDF changed between captures')
    payload,original = next(iter(originals.values()))
    primary = reader_act_evidence.replay(payload,original,directory,target)
    card = Response(lead['url'], _body(directory,original['act_sha256'],3*1024*1024), 200,{})
    if not _card_forms(card,original['original_url'],lead['original_url']) or not _same_decision(decision,primary):
        raise ValueError('Published municipal formats differ in the official card or signed decision')
    # Reuse the PDF decision; the archive job still retains its own exact XHTML and checkpoint.
    return primary
