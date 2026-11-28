"""Verify a retained original outside SQL locks and publish under a revocable job claim."""
import argparse
from datetime import date
import json
from pathlib import Path
import time
from uuid import uuid4

from rebuild.core.encoding import canonical, digest
from rebuild.listings import reader_intake
from rebuild.institutions.sync import connect
from rebuild.catalog.act_delivery import publish_act

_KEY = '(run_id,root_id,publication_day,attempt,ordinal)=(%s,%s,%s,%s,%s)'


def _evidence(payload, checksum, ordinal, directory):
    if digest(canonical(payload)) != checksum:
        raise ValueError('Checkpoint checksum mismatch')
    acts = payload.get('official_acts')
    if not isinstance(acts, list) or type(ordinal) is not int or not 0 <= ordinal < len(acts):
        raise ValueError('Official act missing from the checkpoint')
    act = acts[ordinal]
    if payload['adapter'] == 'sinj':
        from rebuild.listings.range_sinj_intake import replay
        return replay(payload, act, directory, 'official_acts')
    if payload['adapter'] == 'dou':
        from rebuild.listings.range_trf6_dou_progress import PROOF_TYPE, replay_trf6_progress

        if act.get('facts', {}).get('official_evidence_type') == PROOF_TYPE:
            return replay_trf6_progress(payload, act, directory)
        # DOU HTML wrappers change between GETs. The replay verifies both the transport
        # digest and the stable document digest computed from the complete owned article.
        from rebuild.listings.range_dou_authorizations import replay_catalog_authorization
        return replay_catalog_authorization(payload, act, directory)
    from rebuild.listings.range_trf5_acts import PROOF_TYPE as TRF5_DIARY_PROOF

    if payload['adapter'] == 'portal' and act.get('facts', {}).get('official_evidence_type') == TRF5_DIARY_PROOF:
        from rebuild.listings.range_trf5_diary import replay_trf5_act

        return replay_trf5_act(payload, act, directory)
    source = act['source']
    if not any(row.get('url') == source['url'] and row.get('sha256') == source['document_digest']
               and row.get('method') == 'GET' and row.get('status') == 200 for row in payload['requests']):
        raise ValueError('Original official act has no matching successful capture')
    # Select a verifier from the installed registry. Each verifier replays the source chain itself.
    verify = _verifier(payload['root']['id'], 'act')
    if verify is None:
        raise ValueError('No qualified official act verifier for this source')
    return verify(payload, directory, ordinal)


def _collective_act(payload, directory, ordinal):
    from rebuild.listings.date_range import roots_and_profiles
    from rebuild.listings.pilot_schedule import PROFILES, ROOTS
    from rebuild.listings.range_collective_dossier import replay

    (root, url, profile), = roots_and_profiles(ROOTS, PROFILES, [payload['root']['id']])
    if payload['root'] != root:
        raise ValueError('Collective dossier root identity differs')
    return replay(payload, directory, url, profile)[ordinal]


def _active_index_act(payload, directory, ordinal):
    from rebuild.listings.range_active_index import verify_active_index_evidence
    return verify_active_index_evidence(payload, directory)[ordinal]


def _active_index_availability(payload, directory, position):
    from rebuild.listings.range_active_index import verify_active_availability
    return verify_active_availability(payload, directory)[position]


def _court_act(payload, directory, ordinal):
    from rebuild.listings.range_court_dspace import verify_court_act_evidence
    return verify_court_act_evidence(payload, directory)[ordinal]


def _roster_act(payload, directory, ordinal):
    from rebuild.listings.range_unimontes_active import replay_roster_item
    return replay_roster_item(payload, directory, ordinal)


def _roster_availability(payload, directory, position):
    from rebuild.listings.range_unimontes_active import replay_roster_item
    return replay_roster_item(payload, directory, position, availability=True)


def _organizer_news(payload, item, directory, profile):
    from rebuild.listings.range_organizer import replay
    return replay(payload, item, directory, profile['news_scope'])


def _organizer_contract(payload, item, directory, profile):
    from rebuild.listings.range_organizer_contract import replay
    return replay(payload, item, directory, profile)


# Portal protocol -> what its replay can verify. act and availability take (payload, directory, index);
# organizer takes (payload, item, directory, profile). DOU, SINJ and the TRF5 diary proof are chosen by
# adapter or proof type in _evidence before this table is consulted.
VERIFIERS = {
    'collective-official-dossier': {'act': _collective_act},
    'institution-active-index': {'act': _active_index_act, 'availability': _active_index_availability},
    'court-dspace': {'act': _court_act},
    'dated-registration-roster': {'act': _roster_act, 'availability': _roster_availability},
    'official-organizer-news': {'organizer': _organizer_news},
    'official-organizer-contract-tail': {'organizer': _organizer_contract},
}


def _verifier(root_id, kind):
    from rebuild.listings.pilot_schedule import PROFILES
    protocol = json.loads(PROFILES.read_bytes())['profiles'].get(root_id, {}).get('protocol')
    return VERIFIERS.get(protocol, {}).get(kind)


def _item(payload, checksum, ordinal, directory):
    if type(ordinal) is not int or ordinal < 0:
        raise ValueError('Invalid official item offset')
    typed = sum(len(payload.get(key, ())) for key in reader_intake.TYPED)
    if ordinal >= typed and reader_intake.SHARED in payload:
        if digest(canonical(payload)) != checksum:
            raise ValueError('Checkpoint checksum mismatch')
        return 'reader_publication', reader_intake.publication(payload, ordinal - typed)
    acts = payload.get('official_acts', [])
    if ordinal < len(acts):
        return 'act', _evidence(payload,checksum,ordinal,directory)
    entries = payload.get('official_act_availability', [])
    position = ordinal - len(acts)
    if position < 0 or digest(canonical(payload)) != checksum:
        raise ValueError('Invalid official item offset or checkpoint checksum')
    if position >= len(entries):
        index = position - len(entries)
        joint = len(payload.get('official_joint_openings', []))
        if index >= joint:
            from rebuild.listings.date_range import roots_and_profiles
            from rebuild.listings.pilot_schedule import PROFILES, ROOTS
            candidates = payload.get('official_organizer_updates', [])
            offset = index - joint - len(candidates)
            if offset >= 0:
                from rebuild.listings.range_sinj_intake import replay as replay_sinj

                notices = payload.get('official_sinj_followups', [])
                if payload['adapter'] != 'sinj' or offset >= len(notices):
                    raise ValueError('Official reference missing from the checkpoint')
                return 'sinj_followup', replay_sinj(payload, notices[offset], directory, 'official_sinj_followups')
            (root, url, profile), = roots_and_profiles(ROOTS, PROFILES, [payload['root']['id']])
            if payload['root_url'] != url or payload['root'] != root:
                raise ValueError('No reviewed organizer reader for this checkpoint')
            item = candidates[index-joint]
            verify = VERIFIERS.get(profile.get('protocol'), {}).get('organizer')
            if verify is None:
                raise ValueError('No reviewed organizer reader for this checkpoint')
            return 'organizer', verify(payload, item, directory, profile)
        from rebuild.listings.range_active_index import verify_joint_openings
        return 'joint_reference', verify_joint_openings(payload, directory)[index]
    verify = _verifier(payload['root']['id'], 'availability')
    if verify is None:
        raise ValueError('No qualified availability verifier for this source')
    return 'availability', verify(payload, directory, position)


def _publish_item(connection, key, payload, kind, item):
    if kind == 'reader_publication':
        from rebuild.catalog.reader_act_delivery import publish
        return publish(connection, item)
    if kind == 'sinj_followup':
        from rebuild.catalog.sinj_followup_delivery import deliver
        notice, territory = item
        return deliver(connection, notice, territory)
    if kind == 'organizer':
        from rebuild.catalog.organizer_update import publish_organizer
        return publish_organizer(connection, item)
    if kind == 'joint_reference':
        from rebuild.catalog.joint_reference_delivery import publish_joint_reference
        return publish_joint_reference(connection, item)
    from rebuild.listings import active_anchor_store
    if kind == 'act':
        from rebuild.catalog.edition_catalog import reconcile_authorization
        outcome = reconcile_authorization(connection,item)
        if outcome is None:
            if 'collective_authorizations' in item['facts']:
                from rebuild.catalog.edition_authorization_link import publish_collective
                outcome = publish_collective(connection,item)
            else:
                outcome = publish_act(connection,item)
        if outcome['status'] in ('queued','replayed'):
            active_anchor_store.remember(connection,key,payload,item)
        return outcome
    from rebuild.catalog.availability_delivery import publish_availability
    if item['state'] == 'withheld':
        active_anchor_store.require_prior(connection,key[1],payload,item)
    return publish_availability(connection,item)


def _claim(connection, only=None, recheck=False):
    from rebuild.catalog.legacy_edition_store import release_recovered_authorization
    if only is not None and (not isinstance(only, tuple) or len(only) != 5
            or not all(isinstance(v, str) and v for v in only[:2]) or not isinstance(only[2], date)
            or type(only[3]) is not int or only[3] < 1 or type(only[4]) is not int or only[4] < 0):
        raise ValueError('Expected the complete immutable official intake key')
    if recheck and (only is None or not only[1].startswith('ciga-')):
        raise ValueError('Scoped CIGA retries require the exact immutable CIGA intake key')
    with connection.transaction():
        if only is None:
            release_recovered_authorization(connection)
        selected = (' AND '+_KEY) if only is not None else ''
        available = "state='pending' AND available_at<=clock_timestamp()"
        if recheck:
            # Supported-reader upgrades may reclaim their specific old format hold;
            # never reset attempt history or take another worker's active lease.
            available = f"(({available}) OR (state='held' AND claim_token IS NULL AND tries<5 AND reason=ANY(%s)))"
        args = ((['CIGA page does not belong to a retained dated original','unresolved_opening_anchor',
                  'conflicting_municipal_original','Opening needs independent cross-publisher evidence'],)
                if recheck else ()) + tuple(only or ())
        job = connection.execute('''SELECT run_id,root_id,publication_day,attempt,ordinal,tries
            FROM public.dentro_iaia_official_act_intake WHERE '''+available+selected+'''
            ORDER BY available_at,publication_day,run_id,root_id,ordinal LIMIT 1 FOR UPDATE SKIP LOCKED''',args).fetchone()
        if job is None:
            return None
        *key, tries = job
        token = uuid4()
        # Expiry permits a new owner to verify the immutable source after process loss.
        connection.execute("UPDATE public.dentro_iaia_official_act_intake SET state='pending',claim_token=%s,"
            "available_at=clock_timestamp()+interval '3 minutes' WHERE "+_KEY, (token,*key))
        payload, checksum, inputs = connection.execute('''SELECT payload,receipt_digest,input_digest FROM public.dentro_iaia_date_range_checkpoint
            WHERE (run_id,root_id,publication_day,attempt)=(%s,%s,%s,%s)''',key[:4]).fetchone()
    return key, tries, token, payload, checksum, inputs


def process_one(connection, directory, *, only=None, recheck=False):
    """Recheck one trusted original and preserve ambiguous associations for bounded retry."""
    job = _claim(connection, only, recheck)
    if job is None:
        return {'state':'idle'}
    key,tries,token,payload,checksum,inputs = job
    authority = None
    parent_check = None
    try:
        kind, item = _item(payload,checksum,key[-1],directory)
        if kind == 'reader_publication':
            from rebuild.listings.reader_act_evidence import replay

            authority = reader_intake.verified_target(connection, key[1], key[2], inputs, payload)
            lead = item
            item = replay(payload, lead, directory, authority)
            if lead.get('kind') == 'ciga_open_data':
                from rebuild.catalog.reader_ciga_rendition import prefer_signed_pdf
                item = prefer_signed_pdf(connection,key[1],key[2],inputs,lead,item,directory,authority)
            from rebuild.listings.reader_numbered_correction import NumberedCorrection
            if isinstance(item, NumberedCorrection):
                from rebuild.catalog import reader_numbered_parent as parents
                parent = parents.references(connection, item)
                parent_check = (item, parent)
                item = parents.materialize(item, parent, directory)
        reason = None
    except (OSError, ValueError) as error:
        reason = str(error)[:240] or type(error).__name__
    except (KeyError,IndexError,TypeError):
        reason = 'Malformed retained checkpoint'
    with connection.transaction():
        current = connection.execute("SELECT 1 FROM public.dentro_iaia_official_act_intake WHERE "+_KEY+
            " AND claim_token=%s AND available_at>clock_timestamp() FOR UPDATE",(*key,token)).fetchone()
        if current is None:
            return {'state':'lease_lost'}
        try:
            with connection.transaction():
                if reason is None and authority is not None:
                    current_target = reader_intake.verified_target(connection, key[1], key[2], inputs,
                                                                  payload, lock=True)
                    from rebuild.listings.reader_act_evidence import same_qualification
                    if not same_qualification(authority, current_target):
                        raise ValueError('Official route evidence changed during verification')
                    from rebuild.catalog import reader_numbered_parent as parents
                    if parent_check is not None:
                        notice, earlier = parent_check
                        parents.guard(connection, notice.beneficiary['institution_id'], notice.opening)
                        if parents.references(connection, notice) != earlier:
                            raise ValueError('Municipal opening changed during verification')
                    elif item['lifecycle'] == 'edital_published':
                        parents.guard(connection, item['identity']['issuer_id'], item['identity']['identifier'])
                outcome = _publish_item(connection,key,payload,kind,item) if reason is None else {'status':'pending','reason':reason}
        except ValueError as error:
            outcome = {'status':'pending','reason':str(error)[:240]}
        reason = outcome.get('reason')
        if outcome['status'] in ('queued','replayed'):
            state = 'delivered_to_outbox'
        elif reason in ('unresolved_contest_reference','unresolved_opening_anchor') and tries < 4:
            state = 'pending'
        else:
            state = 'held'
        sequence = outcome['sequence'] if authority is not None and state == 'delivered_to_outbox' else None
        connection.execute('UPDATE public.dentro_iaia_official_act_intake SET state=%s,reason=%s,lifecycle_sequence=%s,tries=tries+1,'
            "claim_token=NULL,available_at=clock_timestamp()+(interval '15 minutes' * %s) WHERE "+_KEY,
            (state,reason,sequence,2**tries,*key))
    return {'state':state,**outcome}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bodies', type=Path, required=True)
    parser.add_argument('--interval', type=int, choices=range(5,301), metavar='5..300')
    args = parser.parse_args()
    with connect() as connection:
        while True:
            outcome = process_one(connection,args.bodies)
            if outcome['state'] != 'idle' or args.interval is None:
                print(json.dumps(outcome), flush=True)
            if args.interval is None:
                return
            if outcome['state'] == 'idle':
                time.sleep(args.interval)


if __name__ == '__main__':
    main()
