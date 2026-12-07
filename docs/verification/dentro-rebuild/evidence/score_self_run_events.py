"""Score blind-step5.jsonl against expected.json: resolved, pending with reason, wrong matches."""
import collections, json, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
exp = json.load(open(sys.argv[2]))['expected']
by_gazette = {e['gazette']: (k, e) for k in ('unimontes', 'ifmg') for e in exp[k]}
ufu = exp['ufu'][0]['issuer_prefix']
score, seen = collections.Counter(), set()
print('rows', len(rows), collections.Counter((r['queue_state'], r['state']) for r in rows))
for r in rows:
    o = r.get('opening') or {}
    hit = by_gazette.get(o.get('gazette'))
    kind = hit[0] if hit else ('ufu' if (o.get('issuer') or '').startswith(ufu) else None)
    ev = r.get('event') or {}
    if kind is None:
        if ev.get('organizer') == 'institution':
            score['wrong: institution event outside the 29'] += 1
            print('WRONG-OUTSIDE', r['contest'][:8], o.get('issuer'), ev)
        continue
    seen.add(o.get('gazette') if hit else r['contest'])
    label = f"{kind} {o.get('number')}/{o.get('year')}"
    if kind == 'ufu':
        verdict = 'ufu pending as expected' if r['state'] != 'resolved' else 'ufu resolved (unexpected)'
        print(r['contest'][:8], label, r['state'], r['issue'], ev or '')
        score[verdict] += 1
        continue
    e = hit[1]
    docs = next((m for m in r.get('manifest', []) if m['tab'] == 'documents'), None)
    if r['state'] != 'resolved':
        score[f'{kind} pending: {r["issue"]}'] += 1
        print(r['contest'][:8], label, 'PENDING', r['issue'])
    elif (ev['url'], ev['id']) != (e['url'], e['id']):
        score[f'{kind} WRONG match'] += 1
        print(r['contest'][:8], label, 'WRONG', ev, 'expected', e['url'], e['id'])
    else:
        score[f'{kind} resolved correctly'] += 1
        extra = ''
        if docs is None or 'error' in docs:
            score[f'{kind} documents tab error'] += 1; extra = f' DOCS {docs}'
        else:
            extra = f" docs={docs['entries']} gaps={docs['gaps']} row_issues={docs['row_issues']}"
            if kind == 'unimontes' and e['gazette'] not in docs['urls']:
                score['unimontes documents missing the approved PDF'] += 1; extra += ' APPROVED-PDF-NOT-LISTED'
            if kind == 'ifmg' and docs['entries'] < e['documents_at_least']:
                score['ifmg fewer documents than surveyed'] += 1
        print(r['contest'][:8], label, 'OK', ev['url'].split('/')[-2] or ev['url'], extra)
missing = [g for g in by_gazette if g not in seen]
print('expected but not in queue:', missing)
for k, v in sorted(score.items()): print(f'{v:3} {k}')
