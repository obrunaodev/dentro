"""Traverse the dated Executive journal from the São Paulo official summary."""
import re

from rebuild.core.encoding import digest
from rebuild.listings import source_sp_chapter as chapter, source_sp_doe as doe
from rebuild.transport.http import MIB
from rebuild.transport.bodies import retain
from rebuild.listings.range_sp_doe import _retain_media


def _original(fetch, act, parent):
    source = _retain_media(fetch, fetch(act.url, parent=parent, limit=chapter.ORIGINAL_LIMIT))
    doc, text = chapter.original(act, source)
    attachments = doc.get('attachments')
    if not isinstance(attachments, list) or len(attachments) > 100:
        raise ValueError('Unverified Executive attachment list')
    files = []
    for attachment in attachments:
        if (not isinstance(attachment, dict) or not doe._UUID.fullmatch(str(attachment.get('id', '')))
                or not isinstance(attachment.get('name'), str) or not attachment['name'].strip()):
            raise ValueError('Unverified Executive attachment identity')
        files.append({'url': doe.API + '/v2/publications/attachment/downloadattachment/' + attachment['id'],
                      'name': attachment['name']})
    return {'url': act.url, 'public_url': doe.PUBLIC + act.slug, 'date': act.day.isoformat(),
            'kind': 'json_article', 'title': act.title, 'auth_code': doc['authCode'],
            'hierarchy': list(act.layers), 'issuer_id': doc['sectionId'], 'summary_url': parent,
            'document_sha256': retain(fetch.directory, source.raw), 'text_sha256': retain(fetch.directory, text.encode()),
            'source_attachments': files}


def _section(fetch, day, journal, sections_url, section_id, name, result):
    url = chapter.summary_url(day, journal, section_id)
    page = _retain_media(fetch, fetch(url, parent=sections_url))
    rows = chapter.listing(day, journal, section_id, name, page)
    candidates = [r for r in rows if r.priority < 2]
    result['archive_coverage'].append({'date': day.isoformat(), 'section': name, 'url': url,
                                      'sha256': digest(page.raw), 'listed_acts': len(rows),
                                      'recruitment_leads': len(candidates),
                                      'other_summary_rows': len(rows) - len(candidates)})
    return [(r.priority, r.id, r, url) for r in candidates]


def _attachments(fetch, originals, gaps):
    for item in originals:
        for file in item['source_attachments']:
            if not re.search(r'\.pdf$', file['name'], re.I):
                continue
            try:
                response = fetch(file['url'], parent=item['url'], limit=8 * MIB)
                media = response.headers.get('content-type', '').split(';')[0].strip().lower()
                if (response.url != file['url'] or response.status != 200 or media not in
                        ('application/pdf', 'application/octet-stream') or not response.raw.startswith(b'%PDF-')
                        or b'%%EOF' not in response.raw[-1024:]):
                    raise ValueError('Executive attachment lacks a complete official PDF')
                file['sha256'] = retain(fetch.directory, response.raw)
                file['size'] = len(response.raw)
            except (ValueError, OSError) as error:
                gaps.append({'url': file['url'], 'reason': str(error)[:180]})


def scan(root, day, fetch):
    """Cover all sections, prioritize opening leads and retain every unverified candidate as a gap."""
    if root != doe.ROOT:
        raise ValueError('Official DOE summary required')
    result = {'editions': [], 'publications': [], 'original_documents': [], 'gaps': [], 'archive_coverage': []}
    doe.verify_root(fetch(root))
    url = chapter.journals_url(day)
    dated = _retain_media(fetch, fetch(url, parent=root))
    journal = chapter.journal(day, dated)
    if journal is None:
        result['archive_coverage'].append({'date': day.isoformat(), 'url': url, 'sha256': digest(dated.raw),
                                          'listed_acts': 0, 'executive_edition': False})
        return result
    section_url = chapter.sections_url(day, journal)
    sections = chapter.sections(day, journal, _retain_media(fetch, fetch(section_url, parent=url)))
    candidates = []
    for section_id, name in sections.items():
        try:
            candidates.extend(_section(fetch, day, journal, section_url, section_id, name, result))
        except (OSError, ValueError) as error:
            result['gaps'].append({'url': chapter.summary_url(day, journal, section_id), 'reason': str(error)[:180]})
    if len({c[1] for c in candidates}) != len(candidates):
        raise ValueError('A DOESP original is claimed by more than one section')
    for _, _, act, parent in sorted(candidates):
        try:
            item = _original(fetch, act, parent)
        except (OSError, ValueError) as error:
            result['gaps'].append({'url': act.url, 'reason': str(error)[:180]})
            continue
        result['original_documents'].append(item)
        result['publications'].append(item)
    _attachments(fetch, result['original_documents'], result['gaps'])
    return result
