"""Represent observed institutional availability independently of the original publication act."""
import re
from urllib.parse import urlsplit

from rebuild.events.act_snapshots_evidence import act_key
from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_http import SourceFailure
from rebuild.listings.range_pbh_recruitment import DETAIL, DOM_ACT, HOME, PORTAL_PDF


MAX_ANCHORS = 96
DIGEST = re.compile('[0-9a-f]{64}')


def pbh_anchors(payload):
    """Recover exact institution-detail anchors from a qualified active index checkpoint."""
    from rebuild.listings.range_active_index import _pbh_opening_source

    if payload.get('root_url') != HOME:
        return []
    anchors = []
    for act in payload.get('official_acts', ()):
        matched = []
        for item in payload.get('active_candidates', ()):
            try:
                identity, day, gazette, document = _pbh_opening_source(
                    item, roster_version=payload.get('pbh_roster_version', 1))
            except SourceFailure:
                continue
            if (identity, day, gazette, document) == (
                    act['identity']['identifier'], act['published_on'],
                    act['facts'].get('official_gazette_url'), act['source']['url']):
                matched.append(item['url'])
        if len(matched) != 1:
            raise SourceFailure('active_pbh_prior_anchor_ambiguous')
        anchors.append({'detail_url': matched[0], 'identity': act['identity'],
                        'source_identity': {'url': act['source']['url'], 'document_digest': act['source']['document_digest'],
                                            'official_gazette_url': act['facts']['official_gazette_url']}})
    return anchors


def index_anchors(anchors):
    """Require bounded, unduplicated official detail anchors qualified by the caller."""
    if not isinstance(anchors, (tuple, list)) or len(anchors) > MAX_ANCHORS:
        raise SourceFailure('active_pbh_prior_anchors_invalid')
    indexed, act_keys = {}, set()
    for anchor in anchors:
        if not isinstance(anchor, dict) or set(anchor) != {'detail_url', 'identity', 'source_identity'}:
            raise SourceFailure('active_pbh_prior_anchor_invalid')
        url, source, identity = (anchor[key] for key in ('detail_url', 'source_identity', 'identity'))
        key = act_key(identity)
        parts = urlsplit(url)
        if (not url.startswith(HOME) or parts.query or parts.fragment or not DETAIL.fullmatch(parts.path)
                or not isinstance(source, dict) or set(source) != {'url', 'document_digest', 'official_gazette_url'}
                or not PORTAL_PDF.fullmatch(source.get('url', ''))
                or not DIGEST.fullmatch(source.get('document_digest', ''))
                or not DOM_ACT.fullmatch(source.get('official_gazette_url', ''))
                or identity['kind'] != 'edital' or key in act_keys or url in indexed):
            raise SourceFailure('active_pbh_prior_anchor_invalid')
        indexed[url] = anchor
        act_keys.add(key)
    return indexed


def availability(anchor, observed_on, source, state, reason):
    """Build one immutable source observation without declaring a procedural stage."""
    observation = {'identity': anchor['identity'], 'source_identity': anchor['source_identity'],
                   'observed_on': observed_on, 'observation_source': source, 'state': state, 'reason': reason}
    return dict(observation, proof_id=digest(canonical(observation)))
