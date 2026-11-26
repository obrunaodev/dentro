"""Replay a state Executive original through its published journal, section, summary and attachments."""
from dataclasses import replace
from datetime import date
import re
from pathlib import Path
from shutil import which
from time import monotonic

from rebuild.institutions.source import canonical, digest
from rebuild.listings import reader_sp_state_opening, source_sp_chapter as chapter, source_sp_doe as doe
from rebuild.listings.reader_capture import capture
from rebuild.native.adapter import _run


def authority(target):
    """Require the current state Executive scope and its independently verified original."""
    proof = target['publisher_evidence']
    if (target['root'].get('scope') != chapter.SCOPE or target['root'].get('branch') != 'executive'
            or target['root'].get('kind') != 'publication_directory' or target['url'] != doe.ROOT
            or target['profile'].get('protocol') != chapter.PROTOCOL
            or proof.get('scope') != chapter.SCOPE or proof.get('root') != doe.ROOT
            or proof.get('verification') != chapter.QUALIFICATION or proof.get('chapter') != chapter.CHAPTER
            or any(not re.fullmatch(r'[0-9a-f]{64}', str(proof.get(k, '')))
                   for k in ('original_sha256', 'listing_sha256', 'journals_sha256', 'sections_sha256'))):
        raise ValueError('Unverified Executive journal qualification')


def _capture(rows, url, parent, directory, *, checksum=None, json=True):
    parents, sha, response = capture(rows, url, directory, checksum=checksum, limit=chapter.ORIGINAL_LIMIT)
    if parents != {parent}:
        raise ValueError('Executive archive link is not uniquely rooted')
    if json:
        media = {row.get('content_type') for row in rows if row.get('url') == url
                 and row.get('status') == 200 and row.get('method') == 'GET' and row.get('sha256') == sha}
        if len(media) != 1 or not isinstance(value := media.pop(), str):
            raise ValueError('Executive archive lacks consistent JSON media evidence')
        response = replace(response, headers={'content-type': value})
    return sha, response


def _article(day, rows, item, directory):
    _, landing = _capture(rows, doe.ROOT, None, directory, json=False)
    doe.verify_root(landing)
    journals = chapter.journals_url(day)
    js, listing = _capture(rows, journals, doe.ROOT, directory)
    journal = chapter.journal(day, listing)
    if journal is None:
        raise ValueError('No Executive edition for the requested date')
    sections = chapter.sections_url(day, journal)
    ss, listing = _capture(rows, sections, journals, directory)
    branch = chapter.sections(day, journal, listing)
    possible = [x for x in branch if chapter.summary_url(day, journal, x) == item['summary_url']]
    if len(possible) != 1:
        raise ValueError('Original lacks its advertised Executive section')
    sid, = possible
    ls, listing = _capture(rows, item['summary_url'], sections, directory)
    matches = [x for x in chapter.listing(day, journal, sid, branch[sid], listing) if x.url == item['url']]
    if len(matches) != 1:
        raise ValueError('Original absent from its dated Executive summary')
    return matches[0], {'journals_sha256': js, 'sections_sha256': ss, 'listing_sha256': ls}


def verified(payload, item, directory):
    """Verify each source edge and immutable original before returning usable evidence."""
    directory = Path(directory)
    if (item.get('date') != payload['day'] or item.get('kind') != 'json_article'
            or item not in payload.get('original_documents', ()) or item not in payload.get('publications', ())):
        raise ValueError('State original absent from the retained day')
    rows = payload['requests']
    day = date.fromisoformat(payload['day'])
    act, chain = _article(day, rows, item, directory)
    sha, response = _capture(rows, act.url, item['summary_url'], directory, checksum=item['document_sha256'])
    official, text = chapter.original(act, response)
    if (list(act.layers) != item['hierarchy'] or official['sectionId'] != item['issuer_id']
            or item['public_url'] != doe.PUBLIC + act.slug or item['title'] != act.title
            or item['auth_code'] != official['authCode'] or item['text_sha256'] != digest(text.encode())):
        raise ValueError('Executive act, issuer or recovered text differs from its source')
    return act, official, text, {**chain, 'original_sha256': sha}


def _attachment_pages(directory, rows, act, official, item):
    listed = {doe.API + '/v2/publications/attachment/downloadattachment/' + a['id']: a['name']
              for a in official['attachments']}
    for file in item['source_attachments']:
        if not file.get('sha256') or not file['name'].casefold().endswith('.pdf'):
            continue
        if listed.get(file['url']) != file['name']:
            raise ValueError('Attachment is not listed on this Executive original')
        sha, pdf = _capture(rows, file['url'], act.url, directory, checksum=file['sha256'], json=False)
        if not pdf.raw.startswith(b'%PDF-') or b'%%EOF' not in pdf.raw[-1024:]:
            raise ValueError('Incomplete Executive attachment')
        binary = which('pdftotext')
        if binary is None:
            raise ValueError('native_pdf_tool_unavailable')
        text, _ = _run([binary, '-layout', '-enc', 'UTF-8', '-f', '1', '-l', '1', str(directory / sha), '-'],
                       monotonic() + 10, 524288)
        yield text.decode('utf-8')


def replay(payload, item, directory, target):
    """Admit a verified original only after matching the state employer, declaration and regime."""
    authority(target)
    directory = Path(directory)
    act, doc, text, chain = verified(payload, item, directory)
    locator = dict(url=item['public_url'], document_digest=chain['original_sha256'],
                   proof_id=digest(canonical([chapter.SCOPE, act.day.isoformat(), act.url, chain,
                                              item['source_attachments']])))
    return reader_sp_state_opening.qualify(act, doc, text, locator, lambda: _attachment_pages(
        directory, payload['requests'], act, doc, item))
