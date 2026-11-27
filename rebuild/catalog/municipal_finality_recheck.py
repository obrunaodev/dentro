"""Reassess a retained municipal receipt after the final-result reader changes."""
from pathlib import Path

from rebuild.catalog import act_intake, reader_act_delivery, reader_numbered_parent as parents
from rebuild.listings import reader_act_evidence, reader_intake


def _receipt(db, key, *, lock=False):
    return db.execute('''SELECT i.state,i.claim_token,p.receipt_digest,p.input_digest,p.payload
        FROM public.dentro_iaia_official_act_intake i JOIN public.dentro_iaia_date_range_checkpoint p
        USING(run_id,root_id,publication_day,attempt)
        WHERE (i.run_id,i.root_id,i.publication_day,i.attempt,i.ordinal)=(%s,%s,%s,%s,%s)'''
        + (' FOR UPDATE OF i FOR SHARE OF p' if lock else ''), key).fetchone()


def recheck_one(connection, key, directory, *, apply=False):
    """Replay one immutable publisher receipt and sign a proven whole-contest result."""
    from rebuild.catalog.reader_ciga_rendition import prefer_signed_pdf
    if not isinstance(key, tuple) or len(key) != 5 or not isinstance(directory, Path) or type(apply) != bool:
        raise ValueError('Expected one complete intake key, body directory and explicit execution mode')
    row = _receipt(connection, key)
    if row is None:
        raise ValueError('Unknown municipal publication receipt')
    state, claim, checksum, inputs, payload = row
    if claim is not None:
        return {'status':'busy'}
    kind, lead = act_intake._item(payload, checksum, key[-1], directory)
    if kind != 'reader_publication' or lead.get('kind') != 'ciga_open_data':
        raise ValueError('Expected an individually archived municipal original')
    target = reader_intake.verified_target(connection, key[1], key[2], inputs, payload)
    notice = reader_act_evidence.replay(payload, lead, directory, target)
    notice = prefer_signed_pdf(connection,key[1],key[2],inputs,lead,notice,directory,target)
    if not getattr(notice, 'assess_finality', False):
        return {'status':'unqualified'}
    parent = parents.references(connection, notice)
    act = parents.materialize(notice, parent, directory)
    finding = act['facts'].get('whole_homologation')
    if not finding:
        return {'status':'unqualified'}
    if not apply:
        return {'status':'verified','identity':act['identity'],'finding':finding}
    with connection.transaction():
        if _receipt(connection, key, lock=True) != row:
            return {'status':'changed'}
        current = reader_intake.verified_target(connection, key[1], key[2], inputs, payload, lock=True)
        parents.guard(connection, notice.beneficiary['institution_id'], notice.opening)
        if not reader_act_evidence.same_qualification(target,current) or parents.references(connection,notice) != parent:
            return {'status':'changed'}
        outcome = reader_act_delivery.publish(connection, act)
        if outcome['status'] in ('queued','replayed'):
            _require_finding(connection, outcome, parent, finding)
            if state != 'delivered_to_outbox':
                connection.execute("""UPDATE public.dentro_iaia_official_act_intake
                    SET state='delivered_to_outbox',reason=NULL,lifecycle_sequence=%s WHERE """+act_intake._KEY,
                    (outcome['sequence'],*key))
        return outcome


def _require_finding(db, outcome, parent, finding):
    # A second publisher ID can resolve to an earlier neutral act with the same bytes.
    # Keep that alias pending until the original itself has been qualified.
    snap, = db.execute('''SELECT snapshot FROM public.dentro_iaia_official_act_snapshot
        WHERE contest_id=%s AND revision=%s''',(outcome['contest_id'],outcome['revision'])).fetchone()
    if not any(a['references']==[parent['identity']] and all(
            a['facts'].get('whole_homologation', {}).get(k)==finding[k]
            for k in ('basis','opening_document','act_document')) for a in snap['acts']):
        raise ValueError('Original catalog posting requires its own verified final-result receipt')
