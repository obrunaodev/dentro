"""Commit authenticated retirement membership, original rows and proof receipts together."""
import json
from .ingestion_routes import RouteChanged
from .ingestion_storage import encode,identity
from .ingestion_retirement_selection import SUPPORTED_KINDS


def bind_plan(db,key,registered,members,routes,reason,now):
    """Bind one migration permanently to an authenticated selection; reject historical broad plans."""
    binding=db.execute('SELECT * FROM ingestion_retirement_bindings WHERE migration_id=?',(key,)).fetchone()
    plan=db.execute('SELECT * FROM ingestion_retirement_plans WHERE migration_id=?',(key,)).fetchone()
    if binding is not None:
        if (binding['format_version']!=2 or binding['manifest_id']!=registered['id']
                or binding['registration_identity']!=identity(registered)
                or plan is None or json.loads(plan['routes'])!=routes or plan['reason']!=reason):
            raise RouteChanged('Retirement plan selection, ownership or reason changed; use a new migration ID')
        return
    if plan is not None or db.execute('SELECT 1 FROM ingestion_migrations WHERE id=?',(key,)).fetchone():
        raise ValueError('Historical broad retirement plans cannot resume; use a new verified migration ID')
    db.execute('INSERT INTO ingestion_migrations VALUES (?,?,?,?,?)',(key,'','{}',now,now))
    db.execute('INSERT INTO ingestion_retirement_plans VALUES (?,?,?,?)',
        (key,json.dumps(SUPPORTED_KINDS),encode(routes),reason))
    db.execute('INSERT INTO ingestion_retirement_bindings VALUES (?,2,?,?)',(key,registered['id'],identity(registered)))
    db.executemany('INSERT INTO ingestion_retirement_members VALUES (?,?,?,?,?,?,\'pending\',\'{}\',?)',
        [(key,m['candidate_id'],m['representative_id'],m['kind'],m['original_identity'],m['representative_identity'],now) for m in members])


def candidate_batch(db,key,provided,limit):
    """Scan new members first; explicitly supplied obligations can retry deferred IDs behind the cursor."""
    rows=db.execute("SELECT * FROM ingestion_retirement_members WHERE migration_id=? AND outcome='pending' ORDER BY candidate_id LIMIT ?",
                    (key,limit)).fetchall()
    if rows:return [dict(row) for row in rows]
    if not provided:return []
    keys=sorted(provided)
    return [dict(row) for row in db.execute("SELECT * FROM ingestion_retirement_members WHERE migration_id=? AND outcome='deferred' AND candidate_id IN ("+
        ','.join('?' for _ in keys)+') ORDER BY candidate_id LIMIT ?',(key,*keys,limit)).fetchall()]


def record_outcome(db,key,member,outcome,receipt,now):
    """Retain a bounded, addressable proof outcome without changing the selected identities."""
    db.execute('UPDATE ingestion_retirement_members SET outcome=?,receipt=?,updated_at=? WHERE migration_id=? AND candidate_id=?',
        (outcome,encode(receipt),now,key,member['candidate_id']))


def cancel_verified(db,key,member,proof,reason,now):
    """Journal the exact original row and current proof in the same transaction as cancellation."""
    row=db.execute('SELECT * FROM worker_jobs WHERE id=?'+(' FOR UPDATE' if hasattr(db,'raw') else ''),(member['candidate_id'],)).fetchone()
    if row is None or identity(dict(row))!=member['original_identity']:
        raise RouteChanged('Original selected job changed before retirement')
    receipt={**proof,'format_version':2,'original_identity':member['original_identity'],
             'representative_id':member['representative_id'],'representative_identity':member['representative_identity']}
    receipt['proof_identity']=identity(receipt)
    db.execute('INSERT INTO ingestion_retired_jobs VALUES (?,?,?,?,?)',
        (key,member['candidate_id'],encode(dict(row)),reason,now))
    db.execute("UPDATE worker_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,last_error=?,updated_at=? WHERE id=?",
        (reason,now,member['candidate_id']))
    record_outcome(db,key,member,'retired',receipt,now)


def finish_batch(db,key,now,processed):
    """Distinguish a scanned selection from a fully resolved retirement and avoid double accounting."""
    counts={row['kind']:row['n'] for row in db.execute("SELECT kind,COUNT(*) AS n FROM ingestion_retirement_members WHERE migration_id=? AND outcome='retired' GROUP BY kind",(key,))}
    pending=db.execute("SELECT COUNT(*) FROM ingestion_retirement_members WHERE migration_id=? AND outcome='pending'",(key,)).fetchone()[0]
    deferred=[row['candidate_id'] for row in db.execute("SELECT candidate_id FROM ingestion_retirement_members WHERE migration_id=? AND outcome='deferred' ORDER BY candidate_id",(key,))]
    row=db.execute("SELECT MAX(candidate_id) AS cursor FROM ingestion_retirement_members WHERE migration_id=? AND outcome<>'pending'",(key,)).fetchone()
    cursor='' if row['cursor'] is None else row['cursor']
    db.execute('UPDATE ingestion_migrations SET cursor=?,counts=?,updated_at=? WHERE id=?',(cursor,encode(counts),now,key))
    return {'migration_id':key,'cursor':cursor,'counts':counts,'processed':processed,
            'scan_complete':pending==0,'complete':pending==0 and not deferred,'pending':pending,'deferred_ids':deferred}
