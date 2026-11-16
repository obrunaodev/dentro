"""Independently derive bounded ST17 window verification from retained receipts."""
import collections,hashlib,json,sys
from pathlib import Path
ROOT=Path('/home/iaia/dentro-st17-20261116T0051'); ST16=Path('/home/iaia/dentro-st16-20261115T2126')
EXPECTED='7703332848834527266'; MANIFEST='ea73473e904b8ff64da1302e7f4021f4eb214e0fe965588f092124724dcf9379'


def load(path):
    raw=path.read_bytes(); return json.loads(raw),hashlib.sha256(raw).hexdigest()


def review():
    errors=[]; hashes={}
    def get(name,path):
        result,hashes[name]=load(path); return result
    plan=get('plan',ROOT/'plan.json'); account=get('accounting',ROOT/'final-accounting-v2.json')
    scope=get('scope',ROOT/'scope-audit/checkpoint.json'); protected=get('protected',ROOT/'protected-tables-final/checkpoint.json')
    before=get('st16_tables',ST16/'full-baseline-20261115T2232/checkpoint.json'); metadata=get('st16_metadata',ST16/'metadata-before.json')
    fixture=get('fixture',ROOT/'fixture.json'); fixture_final=get('fixture_final',ROOT/'fixture-final-verified.json')
    private_before=get('private_before',ROOT/'private-before.json'); private_after=get('private_after',ROOT/'private-after.json'); private=get('private_comparison',ROOT/'private-comparison.json')
    first=get('first_turn',ROOT/'first-turn-complete.json'); rollback=get('rollback',ROOT/'failed-turn-rollback-proof.json'); retry=get('retry_rollback',ROOT/'retry1-rollback-proof.json')
    retry_start=get('retry_start',ROOT/'retry1-start.json'); layout=get('held_layout',ROOT/'held-turn-layout.json')
    st16,hashes['st16_postflight']=load(ST16/'resume3-postflight-final.json')
    if hashes['st16_postflight']!='b1dd292eb4fe4837e95f924aad56b4362ba7ca7e7b3aa78e57a7e1ce17886c33' or not st16.get('complete'):
        errors.append('ST16 qualification proof mismatch')
    if account.get('system_identifier')!=EXPECTED or not account.get('complete') or account.get('migration_id')!=plan['migration_id'] or account.get('ceiling')!=plan['ceiling']:
        errors.append('Final ledger identity or accounting incomplete')
    state=account['state']; totals=account['items']; turns=account['turns']
    if state['max_attempts']!=3 or state['revision']!=turns['turns'] or turns['turns']!=turns['unique_turns'] or totals['items']!=totals['distinct_ids']:
        errors.append('Durable turn or item accounting inconsistent')
    if not scope.get('complete') or scope.get('errors') or scope.get('end_cursor')!=state['cursor'] or len(scope.get('turns',{}))!=turns['turns']:
        errors.append('Independent scoped audit incomplete')
    if scope.get('plan_sha256')!=hashes['plan'] or scope.get('worker_sha256')!=hashlib.sha256((ROOT/'st17_worker-v2.py').read_bytes()).hexdigest() or scope.get('script_sha256')!=hashlib.sha256((ROOT/'st17_scope_audit.py').read_bytes()).hexdigest():
        errors.append('Scoped audit bindings differ')
    counts=collections.Counter(); byte_counts=collections.Counter(); total_input=total_additions=total_raw=0; cursor=0
    records=[]
    for key,info in scope['turns'].items():
        path=ROOT/('turn-'+key+'.json'); audit_path=ROOT/'scope-audit'/('turn-'+key+'.json')
        receipt,receipt_sha=load(path); audited,audit_sha=load(audit_path)
        if receipt_sha!=info['receipt_sha256'] or audit_sha!=info['audit_sha256'] or audited['receipt_sha256']!=receipt_sha or not receipt['verified']:
            errors.append('Turn receipt or independent audit hash mismatch'); continue
        rows={row['id']:row for row in receipt['snapshot']['rows']}; checked={row['id']:row for row in audited['rows']}
        if set(rows)!=set(checked) or len(rows)!=len(receipt['snapshot']['rows']) or len(checked)!=len(audited['rows']):
            errors.append('Turn raw audit scope differs'); continue
        for identity,row in rows.items():
            actual=checked[identity]
            if row['sha256'] is None or not actual.get('raw_verified') or actual.get('before_sha256')!=row['sha256'] or actual.get('after_sha256')!=row['sha256'] or actual.get('bytes')!=row['bytes']:
                errors.append('A scoped raw digest remains unverified or changed')
            else: total_raw+=1
        outcome=receipt['report']['outcomes']
        if {item['id'] for item in outcome}!=set(rows): errors.append('Committed outcome scope differs')
        for item in outcome:
            counts[item['outcome']]+=1; byte_counts[item['outcome']]+=rows[item['id']]['bytes']
        total_input+=receipt['report']['input_bytes']; total_additions+=receipt['verification']['reference_additions']
        expected_ref=receipt['snapshot']['expected_refs_sha256'] if receipt['verification']['normal'] else receipt['snapshot']['before_refs_sha256']
        if audited['refs_sha256']!=expected_ref: errors.append('Scoped reference fingerprint differs')
        records.append((receipt['start_cursor'],receipt['report']['cursor']))
    for start,end in sorted(records):
        if start!=cursor or end<=start: errors.append('Committed cursor chain is not continuous')
        cursor=end
    if cursor!=state['cursor'] or len(records)!=turns['turns'] or total_raw!=totals['items'] or total_input!=turns['prepared_input_bytes']:
        errors.append('Scope, cursor, raw or byte totals differ from ledger')
    ledger_counts={row['outcome']:row for row in account['outcomes']}
    if set(counts)!=set(ledger_counts) or any(counts[k]!=ledger_counts[k]['rows'] or byte_counts[k]!=ledger_counts[k]['original_bytes'] for k in counts):
        errors.append('Per-outcome row or byte totals differ from ledger')
    refs=account['references']; listing=account['listing']
    if refs['total']!=refs['expected_additions'] or refs['total']!=total_additions or refs['outside_scope'] or listing['missing_or_mismatched'] or listing['total']!=listing['expected']+1 or listing['fixture']!=1:
        errors.append('Derived reference or listing-key accounting differs')
    selected=set(before['tables'])-{'source_observations','application_schema_state'}
    if not protected.get('complete') or protected.get('errors') or set(protected['tables'])!=selected or len(selected)!=170:
        errors.append('Final protected-table scan incomplete')
    for name in selected:
        if not protected['tables'].get(name,{}).get('matches') or protected['tables'][name].get('fingerprint')!=before['tables'][name]['fingerprint']:
            errors.append('Protected original table differs: '+name)
    bindings={'before_sha256':hashes['st16_tables'],'metadata_sha256':hashes['st16_metadata'],'fixture_sha256':hashes['fixture'],'plan_sha256':hashes['plan'],'script_sha256':hashlib.sha256((ROOT/'st17_protected_tables_final.py').read_bytes()).hexdigest()}
    if any(protected.get(k)!=v for k,v in bindings.items()): errors.append('Final protected-table bindings differ')
    if (not private.get('matched') or private.get('groups')!=7 or private.get('differences')!=[] or private_before.get('private_state')!=private_after.get('private_state') or
        private.get('before_sha256')!=hashes['private_before'] or private.get('after_sha256')!=hashes['private_after']): errors.append('Private ownership groups differ')
    if not fixture_final.get('complete') or fixture_final['observation_id']!=fixture['observation_id'] or fixture['observation_id']<=plan['ceiling'] or fixture_final['raw_sha256']!=fixture['raw_sha256'] or fixture_final['cursor_at_check']!=state['cursor']:
        errors.append('Above-ceiling fixture proof differs')
    if not first.get('replay_equal') or first.get('cursor')!=5 or not account.get('sequences_match_expected_fixture'):
        errors.append('Replay or fixture sequence proof differs')
    for proof in (rollback,retry):
        if (not proof.get('complete') or proof.get('cursor')!=state['cursor'] or proof.get('revision')!=state['revision'] or proof.get('ledger_turns')!=0 or
            not proof.get('raw_sha256_unchanged') or not proof.get('reference_set_unchanged') or not proof.get('source_run_identity_unchanged')):
            errors.append('Failed-turn rollback proof incomplete')
    events=[json.loads(line) for line in (ROOT/'worker.jsonl').read_text().splitlines()]
    timeouts=[e for e in events if e['event'] in ('commit_exception','retry1_exception')]
    if len(timeouts)!=2 or any(e.get('sqlstate')!='57014' or e.get('durable') for e in timeouts) or retry_start.get('attempts')!=1 or layout.get('write_attempted') is not False:
        errors.append('Bounded timeout/retry evidence differs')
    if not any(e['event']=='worker_start' and e.get('first') is False and e.get('cursor')==5 for e in events): errors.append('Fresh worker restart proof missing')
    return {'window_verified':not errors,'historical_complete':False,'errors':sorted(set(errors)),
            'system_identifier':EXPECTED,'manifest_sha256':MANIFEST,'cursor':state['cursor'],'ceiling':plan['ceiling'],
            'remaining_historical_rows':account['remaining_historical_rows'],'counts':dict(counts),'original_bytes':dict(byte_counts),
            'prepared_input_bytes':total_input,'turns':len(records),'raw_verified':total_raw,'reference_additions':total_additions,
            'held_ids':rollback['ids'],'held_reason':'two bounded SQL statement timeouts; no committed turn',
            'inputs':hashes}


def main():
    result=review(); output=ROOT/'window-review.json'
    with output.open('x') as f: json.dump(result,f,sort_keys=True,indent=2); f.write('\n')
    print(json.dumps(result,sort_keys=True),flush=True)
    if not result['window_verified']: raise SystemExit(1)

if __name__=='__main__': main()
