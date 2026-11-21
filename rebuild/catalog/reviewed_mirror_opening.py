"""Approve a verified opening from an institution's copy of its certified Diário pages."""

import argparse
from datetime import date
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import validate_policy
from rebuild.events.act_snapshots import _lock
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.evidence.spool import MAX_REVIEWED_PDF_BYTES
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_dou_pages import _verify_page
from rebuild.listings.range_handoff import _body
from rebuild.publishers.publisher import portuguese_date
from .act_delivery import publish_act
from .notice_delivery import _DryRun, _Held, _notice, _result, _send_links
from .notice_handoff_links import HTML_BYTES, _listing_rows, _read_artifact, component_download, verified_notice_rows


def _verify_printed(review, pages, declared):
    heading = r'0*([1-9][0-9]{0,5}), DE ' + portuguese_date(date.fromisoformat(review['signed_on']))
    matches = re.findall(r'^\s*EDITAL N[º°] ' + heading + '$', pages[0], re.M | re.I)
    expected = declared.partition('/')[0]
    if matches != [expected] or declared != f"{expected}/{review['signed_on'][:4]}":
        raise ValueError('Printed opening differs from the official listing referral')
    first = normalized(pages[0])
    for statement in (review['issuer'], *review['required_text']):
        if not statement or normalized(statement) not in first:
            raise ValueError('Reviewed issuer or opening passage is missing')
    _verify_page(pages[0], date.fromisoformat(review['published_on']), review['edition'], int(review['page']))


def _opening(review, ref, pdf_url, raw, pages, notices):
    identifier = ref['declared_identifier']
    _verify_printed(review, pages, identifier)
    issuer = review['issuer']
    issuer_id = 'institution:' + digest(canonical(['federal-dou-issuer', normalized(issuer)]))
    identity = dict(issuer_id=issuer_id, kind='edital', identifier=identifier, signed_on=review['signed_on'])
    beneficiary = dict(institution_id=issuer_id, name=issuer, level='federal', power=review['power'],
                       jurisdiction_uf=None, jurisdiction_city=None)
    sha = digest(raw)
    proof = digest(canonical([review, ref, pdf_url, sha]))
    return dict(identity=identity, references=[], beneficiary=beneficiary, lifecycle='edital_published',
                published_on=review['published_on'], source=dict(url=pdf_url, document_digest=sha, proof_id=proof),
                facts={'it_status': review['it_status']}), notices


def _referral_rows(blobs, ref, policy):
    html = _body(blobs, ref['listing_sha256'], HTML_BYTES)
    opening, rows = _listing_rows(html, ref['listing_url'], policy)
    if opening != [{key: value for key, value in ref.items() if not key.startswith('listing_')}]:
        raise ValueError('Opening referral no longer matches the retained event HTML')
    return html, rows


def _match_download(blobs, ref, html, all_refs, pdf_url, policy):
    if component_download(html, ref, pdf_url, policy):
        return
    original, = [row for row in _source_rows(html, ref)
                 if row['provider_id'] and row['provider_id']['protocol'] == 'docman']
    for alternate in all_refs:
        if (alternate == ref or alternate['declared_identifier'] != ref['declared_identifier']
                or alternate['published_on'] != ref['published_on']
                or urlsplit(alternate['listing_url']).netloc != urlsplit(ref['listing_url']).netloc):
            continue
        mirror, _ = _referral_rows(blobs, alternate, policy)
        if component_download(mirror, alternate, pdf_url, policy) == original['provider_id']['id']:
            return
    raise ValueError('Opening referral does not identify the exact PDF in its own source component')


def _source_rows(html, ref):
    from rebuild.blind.handoff import _StaticHandoffHTML
    from rebuild.blind.handoff_trust import canonical_url

    for row in _StaticHandoffHTML(html.decode('utf-8')).rows(ref['listing_url']):
        try:
            if canonical_url(row['href'], ref['listing_url']) == ref['url'] and row['date'] == ref['published_on']:
                yield row
        except ValueError:
            continue


def prepare(review, handoff, policy, pdf_path):
    """Bind a reviewed opening and its notices to exact retained source bodies."""
    validate_policy(policy)
    report = json.loads(_read_artifact(handoff / 'handoff.json', 8 * 1024 * 1024))
    candidates = json.loads(b'[' + b','.join(_read_artifact(handoff / 'candidates.jsonl', 8 * 1024 * 1024).splitlines()) + b']')
    all_refs = [ref for branch in report['reports'] for ref in branch.get('parent_opening_referrals', ())
                if ref['kind'] == 'opening_referral']
    refs = {canonical(ref) for ref in all_refs if ref['url'] == review['referral']}
    if len(refs) != 1:
        raise ValueError('Exactly one original opening referral is required')
    ref = json.loads(refs.pop())
    blobs = (handoff / 'blobs').resolve()
    html, rows = _referral_rows(blobs, ref, policy)
    _match_download(blobs, ref, html, all_refs, review['pdf_url'], policy)
    raw = _read_artifact(pdf_path, MAX_REVIEWED_PDF_BYTES)
    if digest(raw) != review['pdf_sha256']:
        raise ValueError('Opening PDF differs from the approved original')
    notices = verified_notice_rows(blobs, ref, candidates, rows, policy=policy, html=html).get('verified_notice_links')
    if not notices:
        raise ValueError('No independently verified notice bodies for the opening')
    pages = _pdf_text(raw, time.monotonic() + 30)
    return _opening(review, ref, review['pdf_url'], raw, pages, notices)


def deliver(connection, opening, notices, *, dry_run=False):
    """Commit the reviewed opening and its notices on one signed outbox transaction."""
    try:
        with connection.transaction():
            keys = {act_key(opening['identity']), *(act_key(_notice(opening, row)['identity']) for row in notices)}
            for key in sorted(keys):
                _lock(connection, key)
            initial = publish_act(connection, opening)
            if initial['status'] not in ('queued', 'replayed'):
                raise _Held(initial['reason'])
            contest = initial['contest_id']
            return _result(dict(status='published', contest_id=contest, opening=initial,
                                notices=_send_links(connection, opening, contest, notices)), dry_run)
    except _DryRun as preview:
        return preview.outcome


def main():
    """Dry-run by default and deliver only after an explicit operator approval."""
    from rebuild.listings.runner import connect

    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('review', 'handoff', 'policy', 'pdf'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--publish', action='store_true')
    args = parser.parse_args()
    review = json.loads(_read_artifact(args.review, 32768))
    policy = json.loads(_read_artifact(args.policy, 256 * 1024))
    opening, notices = prepare(review, args.handoff, policy.get('policy', policy), args.pdf)
    with connect() as connection:
        result = deliver(connection, opening, notices, dry_run=not args.publish)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
