"""Resolve exact gazette follow-up notices against current signed openings."""

import re

from psycopg.types.json import Jsonb

from rebuild.blind.handoff_html import normalized
from rebuild.catalog.act_delivery import publish_act
from rebuild.events.act_snapshots import _lock
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.listings.dossier_event_authority import opening_act


def _matches(snapshot, notice, territory):
    opening = opening_act(snapshot)
    beneficiary = snapshot['beneficiary']
    if (not opening or any(beneficiary[key] != value for key, value in territory.items())
            or opening['identity']['signed_on'] != notice['opening_signed_on']):
        return False
    printed = re.match(r'^0*(\d+)/(20\d{2})\b', opening['identity']['identifier'])
    employer = normalized(beneficiary['name'])
    return bool(printed and '/'.join(printed.groups()) == notice['opening_number']
                and re.search(r'(?<!\w)' + re.escape(employer) + r'(?!\w)', notice['opening_context']))


def deliver(db, notice, territory, *, recovered=None):
    """Attach a neutral notice once, withholding it when the original cannot be resolved uniquely."""
    with db.transaction():
        _lock(db, 'sinj-followup:' + notice['opening_signed_on'] + ':' + notice['opening_number'])
        pattern = Jsonb([{'identity': {'kind': 'edital', 'signed_on': notice['opening_signed_on']},
                          'lifecycle': 'edital_published'}])
        rows = db.execute("""SELECT s.snapshot FROM dentro_iaia_official_act_snapshot s
            WHERE s.snapshot->'acts' @> %s AND s.snapshot->'beneficiary' @> %s
              AND NOT EXISTS (SELECT 1 FROM dentro_iaia_official_act_snapshot h
                  WHERE h.contest_id=s.contest_id AND h.revision>s.revision)
            ORDER BY s.contest_id LIMIT 101""", (pattern, Jsonb(territory))).fetchall()
        matches = [snapshot for snapshot, in rows if _matches(snapshot, notice, territory)]
        if recovered is not None and not rows:
            return _admit_with_notice(db, recovered, notice, territory)
        if len(rows) > 100 or len(matches) > 1:
            return {'status': 'held', 'reason': 'opening_reference_ambiguous'}
        if not matches:
            return {'status': 'held', 'reason': 'signed_opening_missing_requires_official_status_review'}
        snapshot, = matches
        opening = opening_act(snapshot)
        identity = dict(issuer_id=opening['identity']['issuer_id'], kind='publicacao',
                        identifier='Edital ' + notice['identifier'], signed_on=notice['signed_on'])
        # Keep this act neutral. A result for one stage cannot close the concurso.
        act = dict(identity=identity, references=[opening['identity']], beneficiary=opening['beneficiary'],
                   lifecycle=None, published_on=notice['published_on'], facts={},
                   source=dict(url=notice['edition_url'], document_digest=notice['edition_sha256'],
                               proof_id=notice['proof_id']))
        for key in sorted((act_key(identity), act_key(opening['identity']))):
            _lock(db, key)
        _lock(db, snapshot['contest_id'])
        head = db.execute('''SELECT revision FROM dentro_iaia_official_act_snapshot
            WHERE contest_id=%s ORDER BY revision DESC LIMIT 1''', (snapshot['contest_id'],)).fetchone()
        if head != (snapshot['revision'],):
            return {'status': 'held', 'reason': 'opening_changed_before_delivery'}
        return publish_act(db, act, contest_id=snapshot['contest_id'])


def _admit_with_notice(db, opening, notice, territory):
    if not _matches({'beneficiary': opening['beneficiary'], 'acts': [opening]}, notice, territory):
        return {'status': 'held', 'reason': 'recovered_opening_not_bound'}
    employer = opening['beneficiary']['name']
    if db.execute("""SELECT 1 FROM dentro_iaia_official_act_snapshot s
        WHERE s.snapshot->'beneficiary' @> %s AND lower(s.snapshot#>>'{beneficiary,name}')=lower(%s)
          AND EXISTS (SELECT 1 FROM jsonb_array_elements(s.snapshot->'acts') a
                      WHERE a->>'lifecycle' IN ('authorized','preparatory'))
        LIMIT 1""", (Jsonb(territory), employer)).fetchone():
        return {'status': 'held', 'reason': 'existing_authorization_requires_reconciliation'}
    root = publish_act(db, opening)
    if root['status'] != 'queued':
        raise ValueError('Recovered opening could not be published')
    linked = deliver(db, notice, territory)
    if linked.get('contest_id') != root['contest_id'] or linked['status'] != 'queued':
        raise ValueError('Recovered opening and follow-up could not be committed together')
    return linked
