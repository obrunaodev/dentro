"""Approve an organizer's recovered original with independent DOU listing evidence."""

import argparse
from datetime import date
import json
from pathlib import Path
import re
import time

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import edge_allowed, scope_for, validate_policy
from rebuild.evidence.spool import MAX_REVIEWED_PDF_BYTES
from rebuild.institutions.source import canonical, digest
from rebuild.listings.daily_dou_article import article_url
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_dou_pages import _listing_rows as dou_rows, _locator
from rebuild.listings.range_handoff import _body
from .notice_handoff_links import HTML_BYTES, _listing_rows, _read_artifact, verified_notice_rows
from .reviewed_mirror_opening import deliver


def match_declaration(publication, page, issuer):
    """Require the exact indexed edition number and a substantial matching opening paragraph."""
    listing = normalized(publication['title'])
    pattern = r'edital (?:de concurso publico )?n[º°o.]?\s*0*([1-9]\d{0,5})/(20\d{2})'
    indexed = re.fullmatch(pattern, listing)
    headings = [re.fullmatch(pattern, normalized(line)) for line in page.splitlines()]
    if indexed is None or [item.groups() for item in headings if item] != [indexed.groups()]:
        raise ValueError('The original PDF opening number differs from the DOU index')
    excerpt = normalized(publication['excerpt']).removeprefix(listing).strip()
    # The last indexed word can end on a truncation boundary.
    prefix = excerpt.removesuffix('...').rsplit(' ', 1)[0]
    issuer_prefix = re.escape(normalized(issuer)) + r'\s*[,–—-]'
    if (len(prefix) < 140 or not re.match(issuer_prefix, prefix)
            or prefix not in normalized(page)):
        raise ValueError('The original PDF declaration differs from the DOU index')
    return '/'.join(indexed.groups())


def _organizer_rows(handoff, policy, event, original_url):
    report = json.loads(_read_artifact(handoff / 'handoff.json', 8 * 1024 * 1024))
    refs = {canonical(ref) for branch in report['reports'] for ref in branch.get('parent_opening_referrals', ())
            if ref['listing_url'] == event}
    if len(refs) != 1 or scope_for(policy, event)['kind'] != 'organizer':
        raise ValueError('Exactly one qualified organizer event opening referral is required')
    ref = json.loads(refs.pop())
    if edge_allowed(policy, event, original_url) != scope_for(policy, event):
        raise ValueError('The recovered original must belong to the reviewed organizer')
    blobs = (handoff / 'blobs').resolve()
    html = _body(blobs, ref['listing_sha256'], HTML_BYTES)
    observed, rows = _listing_rows(html, event, policy)
    if observed != [{key: value for key, value in ref.items() if not key.startswith('listing_')}]:
        raise ValueError('Organizer opening referral does not match the retained event')
    candidates = [json.loads(line) for line in _read_artifact(
        handoff / 'candidates.jsonl', 8 * 1024 * 1024).splitlines() if line]
    notices = verified_notice_rows(blobs, ref, candidates, rows, policy=policy, html=html)
    return ref, notices.get('verified_notice_links', [])


def prepare(review, dou, handoff, policy, pdf):
    """Cross-check the original with its independent DOU index and official organizer archive."""
    validate_policy(policy)
    capture = json.loads(_read_artifact(dou / 'receipt.json', 12 * 1024 * 1024))
    day = date.fromisoformat(capture['day'])
    claimed, = [row for row in capture['publications'] if row['publication_id'] == review['publication_id']]
    source = article_url(claimed)
    _locator(claimed)
    listing_digest, original_rows = dou_rows(capture, day, claimed['listing_url'], (dou / 'bodies').resolve())
    actual = original_rows[review['publication_id']]
    if actual != claimed:
        raise ValueError('The retained DOU listing does not reproduce the approved row')
    raw = _read_artifact(pdf, MAX_REVIEWED_PDF_BYTES)
    if digest(raw) != review['pdf_sha256']:
        raise ValueError('The organizer PDF digest differs from the reviewed original')
    pages = _pdf_text(raw, time.monotonic() + 30)
    issuer = review['issuer']
    identifier = match_declaration(actual, pages[0], issuer)
    ref, notices = _organizer_rows(handoff, policy, review['event'], review['pdf_url'])
    if not notices or (ref['declared_identifier'] and ref['declared_identifier'] != identifier):
        raise ValueError('The organizer event does not establish the same concurso and notices')
    # The DOU date identifies this opening when the original has no separate printed signature date.
    issuer_id = 'institution:' + digest(canonical(['federal-dou-issuer', normalized(issuer)]))
    identity = dict(issuer_id=issuer_id, kind='edital', identifier=identifier, signed_on=day.isoformat())
    beneficiary = dict(institution_id=issuer_id, name=issuer, level='federal', power=review['power'],
                       jurisdiction_uf=None, jurisdiction_city=None)
    proof = digest(canonical([source, listing_digest, ref, review]))
    opening = dict(identity=identity, references=[], beneficiary=beneficiary, lifecycle='edital_published',
                   published_on=day.isoformat(), source=dict(url=review['pdf_url'], document_digest=digest(raw),
                                                            proof_id=proof), facts={'dou_listing_url':source})
    return opening, notices


def main():
    """Verify the batch and dry-run unless the operator explicitly publishes."""
    from rebuild.listings.runner import connect

    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('review', 'dou', 'handoff', 'policy', 'pdf'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    review = json.loads(_read_artifact(args.review, 32768))
    policy = json.loads(_read_artifact(args.policy, 256 * 1024))
    opening, notices = prepare(review, args.dou, args.handoff, policy.get('policy', policy), args.pdf)
    with connect() as connection:
        result = deliver(connection, opening, notices, dry_run=not args.publish)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
