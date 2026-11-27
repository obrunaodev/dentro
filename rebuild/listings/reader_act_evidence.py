"""Verify the original behind a reader lead before it can enter shared signed intake."""

from datetime import date
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from rebuild.institutions.source import canonical, digest
from rebuild.listings import range_amm_mt, range_municipal_html, range_sigpub, source_amm_mt, source_sigpub
from rebuild.listings.reader_capture import capture as _capture
from rebuild.listings.reader_municipal_opening import qualify
from rebuild.listings import reader_ciga, reader_dom_es, reader_sp_doe
from rebuild.listings.scope_policy import applicable
from rebuild.listings.scout_organizer import _parse_referral_html


def _rooted(receipts, listing, root, reader):
    # SIGPub constructs each date/page directly from its verified entity search. Other
    # readers may reach the listing through previous pages of the same official archive.
    edges = {}
    for row in receipts:
        if row.get('status') == 200 and row.get('method') == 'GET' and row.get('sha256'):
            edges.setdefault(row['url'], set()).add(row['parent'])
    if None not in edges.get(root, ()):
        return False
    if reader is _sigpub:
        return root in edges.get(listing, ())
    seen, frontier = set(), {listing}
    while frontier:
        url = frontier.pop()
        if url == root:
            return True
        seen.add(url)
        frontier.update(p for p in edges.get(url, ()) if p not in seen and p and
                        urlsplit(p).netloc == urlsplit(root).netloc)
    return False


def _sigpub(root, stamp, profile, listing, article):
    route = profile['entity_route']
    page = parse_qs(urlsplit(listing.url).query).get('busca_avancada[pagina]', [])
    if (root != range_sigpub.search_root(route) or len(page) != 1 or not re.fullmatch(r'[1-9][0-9]{0,8}', page[0])
            or listing.url != source_sigpub._search(route, stamp, stamp, int(page[0]))):
        raise ValueError('SIGPub original lacks an exact dated entity listing')
    html = source_sigpub._SigpubHTML(listing.raw.decode())
    urls, cards = source_sigpub._matches(html, route, stamp, stamp)
    source_sigpub._confirm_listing(html, route, stamp, stamp, int(page[0]), cards)
    if article.url not in urls:
        raise ValueError('SIGPub listing does not advertise this original')
    return route['label'], source_sigpub.original_text(article, article.url)


def _municipal_html(root, stamp, profile, listing, article):
    if (not re.fullmatch(re.escape(root) + r'(?:\?pagina=[1-9][0-9]*)?', listing.url)
            or range_municipal_html.listed(listing, root).get(article.url) != stamp):
        raise ValueError('Municipal article lacks its dated publisher card')
    body = range_municipal_html.original_text(article, root, stamp, profile)
    publisher = range_municipal_html._identity(article, root, stamp, profile)['publisher']['name']
    return publisher, body


def _amm(root, stamp, profile, listing, article):
    entity = profile['entity']
    if root != source_amm_mt.entity_root(entity['entity_id']):
        raise ValueError('AMM-MT original lacks an exact entity root')
    if (listing.url != root + '&dates=' + stamp
            and not listing.url.startswith(root + '&dates=' + stamp + '&')):
        raise ValueError('AMM-MT listing falls outside the dated issuer search')
    rows = range_amm_mt._listed_page(_parse_referral_html(listing.raw), entity, stamp)
    if (stamp, article.url) not in rows:
        raise ValueError('AMM-MT listing does not advertise this original')
    return entity['label'], source_amm_mt.read_original(article, article.url, stamp, entity['short'])


_READERS = {'sigpub': _sigpub, 'municipal-html-diary': _municipal_html, 'amm-mt-entity-daily': _amm}


def _qualified_reader(target):
    profile, proof = target['profile'], target.get('publisher_evidence', {})
    if not isinstance(proof, dict):
        raise ValueError('Current publisher verification is unavailable')
    protocol = profile.get('protocol', profile['adapter'])
    if protocol == 'scoped-edition-daily' and profile.get('edition_journal'):
        from rebuild.listings import reader_municipal_issue

        reader_municipal_issue.authority(target)
        return reader_municipal_issue.replay
    if protocol == 'sp-doe-executive-chapter':
        from rebuild.listings import reader_sp_chapter

        reader_sp_chapter.authority(target)
        return reader_sp_chapter.replay
    if protocol == 'ciga-entity-daily':
        reader_ciga.authority(target)
        return reader_ciga.reconstruct
    if protocol == 'dom-es-daily':
        reader_dom_es.authority(target)
        return reader_dom_es.reconstruct
    if protocol == 'sp-doe-municipal-daily':
        reader_sp_doe.authority(target)
        return reader_sp_doe.reconstruct
    reader = _READERS.get(protocol)
    if reader is None:
        raise ValueError('Original act verification is pending for this official reader format')
    if reader is _municipal_html:
        if (proof.get('verification') != 'municipal_archive_dated_html_original'
                or proof.get('profile') != profile or proof.get('root') != target['url']):
            raise ValueError('Archived municipal publisher qualification differs from the enrolled reader')
    else:
        fields, qualification = (('entity_route', 'sigpub_entity_and_dated_article') if reader is _sigpub
                                 else ('entity', 'amm_mt_entity_and_dated_original'))
        if proof.get('verification') != qualification or any(proof.get(k) != v for k, v in profile[fields].items()):
            raise ValueError('Publisher qualification does not cover this entity and reader')
    return reader


def same_qualification(original, current):
    """Recheck the enrolled authority while allowing a newer qualifying publisher sample."""
    if not all(isinstance(value,dict) for value in (original,current)):
        raise ValueError('Original and current enrolled reader required')
    return (all(original.get(key) == current.get(key) for key in ('root','url','profile'))
            and _qualified_reader(current) is _qualified_reader(original))


def _ciga_act(scope, issuer, text, day, source, *, publisher_title='', opening_only=False):
    from rebuild.blind.handoff_html import normalized
    from rebuild.listings.reader_compound_correction import inspect
    from rebuild.listings.reader_compound_opening import TITLE

    # The card may name the parent concurso; the signed edital carries the full compound number.
    if TITLE.match(normalized(text[:5000])):
        return qualify(scope,issuer,text,day,source)
    if opening_only:
        from rebuild.listings.reader_historic_opening import qualify as historic_opening

        result = historic_opening(scope,issuer,text,day,source,publisher_title)
        if result is None:
            from rebuild.listings.reader_ciga_notices import inspect as historical_notice

            result = historical_notice(scope,issuer,text,day,source,publisher_title=publisher_title)
            if not getattr(result, 'assess_finality', False):
                raise ValueError('Historical search candidate is not an original opening')
        return result
    from rebuild.listings.reader_ciga_notices import inspect as referred_notice

    amendment = inspect(scope, issuer, text, day, source)
    if amendment is not None:
        return amendment
    notice = referred_notice(scope, issuer, text, day, source, publisher_title=publisher_title)
    return notice if notice is not None else qualify(scope, issuer, text, day, source)


def replay(payload, item, directory, trusted_target):
    """Reconstruct an act from the enrolled source, retained dating card and original article."""
    if (not isinstance(payload, dict) or not isinstance(item, dict) or not isinstance(trusted_target, dict)
            or trusted_target.get('root') != payload.get('root') or trusted_target.get('url') != payload.get('root_url')):
        raise ValueError('Reader checkpoint differs from its verified publisher enrollment')
    profile, root = trusted_target['profile'], trusted_target['root']
    if profile['adapter'] != payload['adapter']:
        raise ValueError('Reader adapter differs from its verified publisher enrollment')
    reader = _qualified_reader(trusted_target)
    if profile.get('protocol') in ('sp-doe-executive-chapter','scoped-edition-daily'):
        return reader(payload, item, directory, trusted_target)
    scope = root['scope']
    if (not applicable(scope) or not scope.startswith('municipal:') or root['kind'] != 'publication_directory'
            or root['branch'] != scope.split(':')[1]):
        raise ValueError('A municipality and its enrolled Diário branch are required')
    stamp, url = payload['day'], item.get('url')
    if reader is reader_ciga.reconstruct:
        if item.get('kind') == 'ciga_open_data':
            from rebuild.listings.reader_ciga_archive import reconstruct

            issuer, text, source = reconstruct(payload, item, directory, trusted_target)
            day = date.fromisoformat(stamp)
            return _ciga_act(scope,issuer,text,day,source,publisher_title=item['title'],
                             opening_only=payload.get('ciga_parent_search') is True)
        original = {k: v for k, v in item.items() if k != 'page'}
        if (item.get('kind') != 'ciga_original' or item.get('date') != stamp
                or original not in payload.get('original_documents', ()) or item not in payload.get('publications', ())):
            raise ValueError('CIGA page does not belong to a retained dated original')
        issuer, text, source, title = reader(payload, item, directory, trusted_target, with_title=True)
        # Preserve the established admission path for other PDF publications.
        from rebuild.blind.handoff_html import normalized
        caption = title if len(title)<=200 and re.search(r'\b(?:homologacao|resultado final)\b',normalized(title)) else ''
        return _ciga_act(scope, issuer, text, date.fromisoformat(stamp), source, publisher_title=caption)
    formats = {reader_dom_es.reconstruct: ('html_article', 'pdf_article'),
               reader_sp_doe.reconstruct: ('json_article',)}.get(reader, ('html_article',))
    if (item.get('kind') not in formats or item.get('date') != stamp or item not in payload.get('original_documents', [])
            or item not in payload.get('publications', []) or not isinstance(item.get('document_sha256'), str)):
        raise ValueError('Lead does not identify an exact dated original act')
    directory = Path(directory).resolve()
    if reader in (reader_dom_es.reconstruct, reader_sp_doe.reconstruct):
        from rebuild.listings.reader_numbered_correction import inspect
        issuer, text, source = reader(payload, item, directory, trusted_target)
        day = date.fromisoformat(stamp)
        numbered = inspect(scope, issuer, text, day, source) if reader is reader_dom_es.reconstruct else None
        return numbered if numbered is not None else qualify(scope, issuer, text, day, source)
    receipts = payload['requests']
    parents, checksum, article = _capture(receipts, url, directory, checksum=item['document_sha256'])
    eligible = sorted(p for p in parents if p and _rooted(receipts, p, trusted_target['url'], reader))
    if not eligible:
        raise ValueError('Selected original lacks a listing linked to its enrolled official root')
    parent = eligible[0]
    _, listing_digest, listing = _capture(receipts, parent, directory)
    issuer, body = reader(trusted_target['url'], stamp, profile, listing, article)
    if digest(body.encode()) != item.get('text_sha256'):
        raise ValueError('Retained text differs from the original article')
    proof = digest(canonical([scope, trusted_target['url'], stamp, parent, listing_digest, url, checksum]))
    return qualify(scope, issuer, body, date.fromisoformat(stamp),
                   {'url': url, 'document_digest': checksum, 'proof_id': proof})
