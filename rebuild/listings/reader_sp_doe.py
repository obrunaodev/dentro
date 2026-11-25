"""Replay original municipal acts from São Paulo's public Diário publisher."""

from dataclasses import replace
from datetime import date

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings import range_sp_doe, source_sp_doe as source


def authority(target):
    """Bind the active reader profile to its current publisher proof and IBGE scope."""
    profile, proof = target['profile'], target['publisher_evidence']
    scope = target['root']['scope']
    if (target['url'] != source.ROOT or profile.get('protocol') != source.PROTOCOL
            or profile.get('entity') != range_sp_doe.qualified_entity(scope, proof)):
        raise ValueError('DOESP reader differs from its verified authority')
    return proof['authority']


def _json_capture(receipts, url, directory, *, checksum=None):
    from rebuild.listings.reader_act_evidence import _capture

    parents, actual, response = _capture(receipts, url, directory, checksum=checksum)
    media_types = {r.get('content_type') for r in receipts if r.get('url') == url and r.get('method') == 'GET'
                   and r.get('status') == 200 and r.get('sha256') == actual}
    if len(media_types) != 1 or not isinstance(media := media_types.pop(), str):
        raise ValueError('DOESP JSON capture lacks consistent HTTP media evidence')
    return parents, actual, replace(response, headers={'content-type': media})


def reconstruct(payload, item, directory, target):
    """Return the issuer, visible text and public URL only after replaying each original edge."""
    from rebuild.listings.reader_act_evidence import _capture

    issuer = authority(target)
    root, receipts, stamp = target['url'], payload['requests'], date.fromisoformat(payload['day'])
    parents, _, landing = _capture(receipts, root, directory)
    source.verify_root(landing)
    summary_url = source.listing_url(stamp)
    days, listing_sha, summary = _json_capture(receipts, summary_url, directory)
    if parents != {None} or days != {root} or item['date'] != payload['day'] or item['kind'] != 'json_article':
        raise ValueError('DOESP original lacks its exact official dated summary')
    entity = target['profile']['entity']
    matching = [act for act in source.listing(stamp, summary)
                if act.url == item['url'] and act.branch == entity['branch']
                and act.issuer_id == entity['issuer_id'] and normalized(act.city) == normalized(entity['city'])]
    if len(matching) != 1:
        raise ValueError('DOESP summary does not uniquely list this original for the enrolled issuer')
    act, = matching
    public_url = source.PUBLIC + act.slug
    previous, checksum, document = _json_capture(receipts, act.url, directory, checksum=item['document_sha256'])
    auth_code, text = source.original(act, document)
    if (previous != {summary_url} or public_url != item['public_url'] or auth_code != item['auth_code']
            or item['text_sha256'] != digest(text.encode())):
        raise ValueError('DOESP original differs from its retained publication evidence')
    locator = {'url': public_url, 'document_digest': checksum,
               'proof_id': digest(canonical([target['root']['scope'], root, stamp.isoformat(), summary_url,
                                             listing_sha, act.url, checksum, public_url]))}
    return issuer, text, locator
