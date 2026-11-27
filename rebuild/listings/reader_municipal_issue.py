"""Replay one numbered opening in a municipal Diário without attaching neighboring acts."""
from datetime import date
from functools import lru_cache
from pathlib import Path
from time import monotonic

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import digest
from rebuild.listings import dated_edition_links, range_municipal_referral as referral, reader_issue_opening
from rebuild.listings.national_source_leads import municipal_identity
from rebuild.listings.reader_capture import capture
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_handoff import _body
from rebuild.listings.range_http import MAX_RESPONSE, MIB


def authority(target):
    """Require the current municipal journal qualification to match the exact enrolled archive."""
    root,profile,proof = target['root'],target['profile'],target.get('publisher_evidence',{})
    scope = root['scope']
    witness = proof.get('daily_reader',{})
    journal = profile.get('edition_journal')
    if (not scope.startswith('municipal:executive:') or root.get('branch') != 'executive'
            or root.get('kind') != 'publication_directory' or profile.get('protocol') != referral.PROTOCOL
            or proof.get('verification') != referral.QUALIFICATION or proof.get('root') != target['url']
            or not isinstance(journal,dict) or witness.get('edition_journal') != journal
            or journal.get('scope') != scope or journal.get('archive') != target['url']
            or journal.get('issuer_portal') != proof.get('issuer_portal') or witness.get('state') != 'ready'
            or profile.get('edition_scope') != scope or witness.get('scope') != scope
            or normalized(municipal_identity(scope)) != profile.get('edition_issuer')
            or profile['edition_issuer'] != witness.get('issuer')):
        raise ValueError('Direct municipal journal ownership is unverified')
    return scope


@lru_cache(maxsize=2)
def _heading_pages(directory, text_sha):
    # Dozens of leads can refer to the same issue. This cache screens only; it cannot approve an act.
    texts = _body(directory,text_sha,16*MIB).decode('utf-8').split('\f')
    accepted = set()
    for number,page in enumerate(texts,1):
        lines = [normalized(s) for s in page.splitlines() if s.strip()]
        if reader_issue_opening.has_heading(lines):
            accepted.add(number)
    return frozenset(accepted)


def opening_page(item, directory):
    """Screen the retained native page for its own opening heading before replaying the PDF."""
    number = item.get('page')
    if item.get('kind') != 'page_lead' or type(number) is not int or not 1 <= number <= 4096:
        raise ValueError('Invalid official edition page lead')
    if number not in _heading_pages(directory,item['page_text_sha256']):
        raise ValueError('Page has no unique numbered municipal opening heading')
    return number


def replay(payload, item, directory, target):
    """Reproduce the dated official link, PDF digest, native pages and signed act boundary."""
    directory = Path(directory)
    scope, number = authority(target), opening_page(item,directory)
    day, root, url = date.fromisoformat(payload['day']), target['url'], item['url']
    editions = [e for e in payload.get('editions',()) if e.get('edition_url') == url]
    if len(editions) != 1 or item.get('date') != payload['day']:
        raise ValueError('No unique dated PDF for this municipal page lead')
    edition, = editions
    if (edition.get('date') != item['date'] or edition.get('reader') != 'dated_pdf_archive'
            or edition.get('edition_sha256') != item['pdf_sha256'] or edition.get('page_text_sha256') != item['page_text_sha256']):
        raise ValueError('Municipal PDF differs from its retained edition checkpoint')
    rows = payload['requests']
    parents,_,listing = capture(rows,root,directory,checksum=edition['listing_sha256'])
    profile = target['profile']
    referral.attest_listing(listing,profile)
    if parents != {None}:
        raise ValueError('Municipal archive did not originate at the enrolled root')
    journal = profile['edition_journal']
    pdf_parent = root
    if 'dioe_client' in journal:
        from rebuild.listings import dioe_archive
        pdf_parent = dioe_archive.index_url(journal,day)
        parents,_,index = capture(rows,pdf_parent,directory,checksum=edition['index_sha256'])
        member = dioe_archive.members(index,journal,day).get(url)
        if parents != {root} or not member or edition.get('index_url') != pdf_parent:
            raise ValueError('Municipal PDF has no matching dated DiOE index receipt')
    elif journal.get('format') == 'wordpress_weekly_journal':
        from rebuild.listings import weekly_journal
        pdf_parent = weekly_journal.replay_parent(listing, edition, day, profile['edition_issuer'], rows, directory)
    elif not any(url in group for group in dated_edition_links.listing(listing, day.isoformat())[0]):
        raise ValueError('Official archive does not advertise this dated municipal PDF')
    parents,sha,original = capture(rows,url,directory,checksum=item['pdf_sha256'],limit=MAX_RESPONSE)
    if parents != {pdf_parent}:
        raise ValueError('Municipal PDF did not originate at its enrolled official archive')
    pages = _pdf_text(original.raw,monotonic()+32)
    if len(pages) != edition.get('pages') or digest('\f'.join(pages).encode()) != item['page_text_sha256']:
        raise ValueError('Retained page text does not match the original municipal PDF')
    if 'dioe_client' in journal:
        dioe_archive.verify_pdf(pages,journal,day,member)
    elif journal.get('format') == 'wordpress_weekly_journal':
        weekly_journal.verify_pdf(pages, journal, day, edition['number'])
    else:
        referral.masthead(pages,{'scope':scope,'edition_issuer':profile['edition_issuer'], 'edition_journal':journal},day)
    return reader_issue_opening.qualify(scope,pages,number-1,day,url,sha)
