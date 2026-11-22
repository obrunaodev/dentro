"""Publish an operator-verified municipal SEI opening through the signed outbox."""
import argparse
from datetime import date
import json
from pathlib import Path
import re

from rebuild.blind.handoff_html import ListingHTML, normalized
from rebuild.catalog.act_delivery import publish_act
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.institutions.source import canonical, digest
from rebuild.listings.runner import connect


def prepare(raw, review):
    """Bind the retained original to its reviewed signature and publication evidence."""
    if digest(raw) != review['sha256'] or len(raw) > 3 * 1024 * 1024:
        raise ValueError('SEI original differs from the reviewed capture')
    page = ListingHTML(raw.decode(review['encoding']))
    titles = [' '.join(node['text']) for node in page.nodes if node['tag']=='title']
    identified = re.fullmatch(r'SEI/[^ ]+ - ([0-9]+) - Edital de Concurso Público',titles[0]) if len(titles)==1 else None
    if not identified or identified[1]!=review['document_number']:
        raise ValueError('SEI title does not identify the reviewed opening')
    return _opening(page,raw,review)


def _opening(page, raw, review):
    number = review['document_number']
    signature = date.fromisoformat(review['signed_on']).strftime('%d/%m/%Y')
    text = ' '.join(' '.join(page.nodes[0]['text']).split())
    if (review['issuer'].casefold() not in text.casefold() or not re.search(
            r'\bem '+re.escape(signature)+r',?\s+às\s+\d{1,2}:\d{2}',text,re.I)
            or not re.search(r'codigo verificador '+number+r'\b',normalized(text[-4000:]))
            or 'edital de abertura de inscricoes' not in normalized(text[:5000])):
        raise ValueError('SEI opening issuer, signature or verification code missing')
    area = review['territory']
    org = 'institution:'+digest(canonical([area,normalized(review['issuer'])]))
    evidence = dict(identity=dict(issuer_id=org,kind='edital',identifier='SEI '+number,signed_on=review['signed_on']),
                    references=[],beneficiary=dict(institution_id=org,name=review['issuer'],**area),
                    lifecycle='edital_published',published_on=review['published_on'],
                    source=dict(url=review['publication_url'],document_digest=digest(raw),
                                proof_id=digest(canonical(review))),facts={'it_status':review['it_status']})
    validate_evidence(evidence)
    return evidence


def main():
    """Dry-run an original and review manifest, or publish through signed intake."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('html',type=Path)
    parser.add_argument('review',type=Path)
    parser.add_argument('--publish',action='store_true')
    args = parser.parse_args()
    evidence = prepare(args.html.read_bytes(),json.loads(args.review.read_bytes()))
    if args.publish:
        with connect() as connection:
            evidence = publish_act(connection,evidence)
    print(json.dumps(evidence,ensure_ascii=False))


if __name__ == '__main__':
    main()
