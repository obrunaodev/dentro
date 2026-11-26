"""Extract only the proved article and its exact signed publisher attachments."""

from dataclasses import replace
from datetime import date
import json
import logging
import re

from rebuild.institutions.source import canonical, digest
from rebuild.listings import reader_intake, source_sp_chapter as chapter, source_sp_doe as doe
from rebuild.listings.dossier_extraction_page import extract_html

_LOG = logging.getLogger(__name__)
_SECTION_BYTES = 16000
_HASH = re.compile(r'[a-f0-9]{64}')


def supports(url):
    """Recognize only public article URLs supported by the Diário format adapter."""
    slug = url.removeprefix(doe.PUBLIC)
    return slug != url and bool(chapter._PUBLIC.fullmatch(slug) or doe._SLUG.fullmatch(slug))


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('publisher_article_duplicate_json_key')
    return result


def sections(raw, source_url=None):
    """Produce bounded logical sections of the official article without following content links."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= chapter.ORIGINAL_LIMIT:
        raise ValueError('publisher_article_outside_bounds')
    doc = json.loads(raw, object_pairs_hook=_unique)
    if (not isinstance(doc,dict) or not isinstance(doc.get('slug'), str) or not supports(doe.PUBLIC+doc['slug'])
            or source_url is not None and source_url != doe.PUBLIC+doc['slug']
            or not all(doe._UUID.fullmatch(str(doc.get(k,''))) for k in ('id','journalId','sectionId'))
            or not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,12}){6,15}',str(doc.get('authCode','')))
            or not isinstance(doc.get('content'),str) or not isinstance(doc.get('title'),str)):
        raise ValueError('publisher_article_shape_unverified')
    if not isinstance(doc.get('date'), str):
        raise ValueError('publisher_article_date_missing')
    date.fromisoformat(doc['date'])
    result = extract_html(doc['content'].encode())
    if result.state != 'indexed':
        raise ValueError(result.issue or 'publisher_article_text_unverified')
    # Split on paragraph/word boundaries. The contiguous slices reproduce the original visible text exactly.
    # Logical sections have no relationship to a printed PDF's page numbers.
    text, results = result.text, []
    while text:
        cut = min(len(text), _SECTION_BYTES)
        while len(text[:cut].encode()) > _SECTION_BYTES:
            cut = max(1, cut * _SECTION_BYTES // len(text[:cut].encode()))
        if cut < len(text):
            pivot = text.rfind('\n', cut//2, cut) if '\n' in text[cut//2:cut] else text.rfind(' ', cut//2, cut)
            if pivot >= 0:
                cut = pivot + 1
        results.append(replace(result, text=text[:cut], method='publisher-json-html', decision={
            **result.decision, 'scope':'signed_publisher_article', 'unit_kind':'logical_section'}))
        text = text[cut:]
    return results


def _edge(requests, url):
    edges = {(r.get('parent'),r.get('sha256'),r.get('bytes')) for r in requests
             if r.get('url') == url and r.get('method') == 'GET' and r.get('status') == 200}
    if len(edges) != 1:
        raise ValueError('publisher_receipt_ambiguous')
    parent, sha, size = edges.pop()
    if not _HASH.fullmatch(str(sha)) or type(size) is not int or size <= 0:
        raise ValueError('publisher_receipt_incomplete')
    return parent, sha, size


def proof_files(payload, item, signed):
    """Bind the article, original PDF receipts and their names to the prior admission's immutable proof."""
    if (payload.get('root_url') != doe.ROOT or item.get('kind') != 'json_article'
            or item.get('public_url') != signed['url'] or item.get('document_sha256') != signed['document_digest']
            or item.get('date') != payload.get('day') or item not in payload.get('original_documents',())):
        raise ValueError('publisher_receipt_wrong_article')
    requests = payload['requests']
    listing, actual, _ = _edge(requests, item['url'])
    if listing != item['summary_url'] or actual != signed['document_digest']:
        raise ValueError('publisher_receipt_wrong_listing')
    chain = {'original_sha256':actual}
    for key in ('listing_sha256','sections_sha256','journals_sha256'):
        listing, chain[key], _ = _edge(requests, listing)
    files = item['source_attachments']
    if (listing != doe.ROOT or payload['root'].get('scope') != chapter.SCOPE
            or digest(canonical([chapter.SCOPE,payload['day'],item['url'],chain,files])) != signed['proof_id']
            or not isinstance(files,list) or len(files)>100):
        raise ValueError('publisher_receipt_wrong_proof')
    result = []
    for file in files:
        if not file.get('sha256') or not file['name'].casefold().endswith('.pdf'):
            continue
        parent, sha, size = _edge(requests,file['url'])
        prefix = doe.API + '/v2/publications/attachment/downloadattachment/'
        if (parent != item['url'] or sha != file['sha256'] or size != file['size']
                or not file['url'].startswith(prefix) or not doe._UUID.fullmatch(file['url'][len(prefix):])
                or not 1 <= len(file['name']) <= 512):
            raise ValueError('publisher_attachment_not_bound_to_signed_article')
        result.append((file['url'],sha,file['name']))
    return result


def enroll(connection, contest, sequence, signed):
    """Rehydrate the exact delivered receipt, without extra downloads or historic-table scans."""
    if not supports(signed['url']) or 'proof_id' not in signed:
        return
    rows = connection.execute("""SELECT j.ordinal,c.receipt_digest,c.payload FROM
        public.dentro_iaia_official_act_intake j JOIN public.dentro_iaia_date_range_checkpoint c
        USING (run_id,root_id,publication_day,attempt)
        WHERE j.lifecycle_sequence=%s AND j.state='delivered_to_outbox'
        AND c.payload->>'root_url'=%s""",(sequence,doe.ROOT)).fetchall()
    for ordinal, receipt, payload in rows:
        if digest(canonical(payload)) != receipt:
            _LOG.warning('Publisher attachment proof held for sequence %s: checkpoint hash changed', sequence)
            continue
        offset = ordinal-sum(len(payload.get(k,())) for k in reader_intake.TYPED)
        if not 0 <= offset < len(payload.get(reader_intake.SHARED,())):
            continue
        try:
            item = reader_intake.publication(payload,offset)
            if item.get('public_url') != signed['url'] or item.get('document_sha256') != signed['document_digest']:
                continue
            if not signed['url'].startswith(doe.PUBLIC+'executivo/'):
                continue
            files = proof_files(payload,item,signed)
        except (KeyError, TypeError, ValueError):
            # Keep the signed original and later contests eligible when an attachment cannot be authenticated.
            _LOG.warning('Publisher attachment proof held for sequence %s: source or receipt mismatch', sequence)
            continue
        for url,sha,title in files:
            connection.execute("""INSERT INTO public.dentro_iaia_original_acquisition
                (contest_id,source_url,content_digest,sequence) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (contest,url,sha,sequence))
            connection.execute("""INSERT INTO public.dentro_iaia_publisher_attachment VALUES
                (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (contest,signed['url'],signed['document_digest'],signed['proof_id'],url,sha,title))
        connection.execute("""INSERT INTO public.dentro_iaia_dossier_extraction_document(content_digest,format)
            SELECT content_digest,'gazette_json' FROM public.dentro_iaia_original_acquisition
            WHERE contest_id=%s AND source_url=%s AND content_digest=%s AND state='archived'
            ON CONFLICT DO NOTHING""",(contest,signed['url'],signed['document_digest']))
