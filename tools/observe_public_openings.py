"""Capture signed opening identities actually visible in the nationwide candidate catalog."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from urllib.parse import urlencode
from urllib.request import urlopen

from tools.daily_listing_control import publish


# Read only the exact revisions rendered by the public API. An inbox timestamp alone
# cannot establish when a candidate could see an opening or how the sender found it.
RECEIVER = """from database import connect
from wire import digest
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.events.lifecycle_document_scope import is_opening
import json,sys
keys=json.load(sys.stdin)
with connect('vps') as db:
    db.execute('SET TRANSACTION READ ONLY')
    db.execute("SET LOCAL statement_timeout='10s'")
    rows=db.execute('''SELECT r.contest_id,r.revision,r.payload,r.payload_digest,i.sequence,i.envelope_digest
      FROM unnest(%s::uuid[],%s::bigint[]) k(id,revision)
      JOIN public.dentro_app_official_lifecycle_revision r ON (r.contest_id,r.revision)=(k.id,k.revision)
      JOIN public.dentro_app_transfer_inbox i USING(message_id)
      JOIN public.dentro_app_transfer_lane l ON l.stream='iaia-events'
          AND l.blocked_through<=l.cursor AND i.sequence<=l.cursor''',tuple(map(list,zip(*keys)))).fetchall()
    output={}
    for key,rev,payload,checksum,seq,envelope in rows:
        if digest(payload)!=checksum or (payload['contest_id'],payload['revision'])!=(str(key),rev):
            raise ValueError('Receiver payload differs from signed revision')
        party=payload['beneficiary']
        scope=':'.join(party[k] or '-' for k in ('level','power','jurisdiction_uf','jurisdiction_city'))
        acts={act_key(a['identity']):[a['identity']['identifier'],a['published_on'],a['source']['url']]
              for a in payload['acts'] if is_opening(a)}
        output[str(key)]={'revision':rev,'scope':scope,'issuer':party['name'],'openings':acts,
                          'receipt':'iaia-events/'+str(seq)+'/'+envelope}
    print(json.dumps(output))
"""


def observe_page(items, signed, url, fingerprint, observed_at):
    """Report current public openings only when the exact signed source and receiver revision agree."""
    if not isinstance(items,list) or not isinstance(signed,dict) or set(signed)!={i['contest_id'] for i in items}:
        raise ValueError('Missing receiver evidence for public catalog rows')
    result=[]
    for item in items:
        key=item['contest_id']
        stored=signed[key]
        if (item['revision']!=stored['revision'] or item['institution']!=stored['issuer']
                or item['match'] not in ('confirmed','unresolved')):
            raise ValueError('Public contest differs from its confirmed receiver revision')
        displayed={a['act_id']:[a['identifier'],a['published_on'],a['source_url']] for a in item['acts']}
        if len(displayed)!=len(item['acts']):
            raise ValueError('Repeated public act identity')
        for act,(edital,day,source) in stored['openings'].items():
            if displayed.get(act)!=[edital,day,source]:
                raise ValueError('Public opening differs from signed official identity')
            result.append(dict(scope=stored['scope'],issuer=stored['issuer'],edital=edital,
                original_url=source,published_on=day,contest_id=key,
                lane='confirmed' if item['match']=='confirmed' else 'to_confirm',
                observed_at=observed_at,evidence=f'{url} [sha256 {fingerprint}, act {act}]',
                signed_receipt=stored['receipt']))
    return result


def capture(base, fetch, receipts, clock):
    """Traverse both public lists and keep historical appearances separate from application opportunities."""
    result={'public':[],'historical':[],'pages':[]}
    seen=set()
    for history in (0,1):
        query={'abrangencia':'brasil','area':'todas','history':history,'limit':100}
        for _ in range(500):
            url=base.rstrip('/')+'/api/catalog/concursos?'+urlencode(query)
            raw=fetch(url)
            if not 0<len(raw)<=8*1024*1024:
                raise ValueError('Unexpected public catalog response size')
            page=json.loads(raw)
            if page['scope']!='nationwide' or not isinstance(page['items'],list) or len(page['items'])>100:
                raise ValueError('Expected bounded nationwide catalog page')
            items=page['items']
            ids=[i['contest_id'] for i in items]
            if len(set(ids))!=len(ids) or seen.intersection(ids):
                raise ValueError('Public contest recurred during pagination; capture again')
            seen.update(ids)
            stamp=clock().isoformat()
            sha=sha256(raw).hexdigest()
            result['pages'].append(dict(url=url,sha256=sha,observed_at=stamp,contests=len(ids)))
            rows=observe_page(items,receipts([(i['contest_id'],i['revision']) for i in items]) if items else {},
                              url,sha,stamp)
            result['historical' if history else 'public'].extend(rows)
            cursor=page['next_cursor']
            if cursor is None:
                break
            if not isinstance(cursor,str) or cursor<=query.get('after',''):
                raise ValueError('Public catalog cursor did not advance')
            query['after']=cursor
        else:
            raise ValueError('Public capture reached its page budget')
    return result


def capture_runtime(base, catalog_runtime):
    """Read the candidate API and verify its current revisions against receiver receipts."""
    def fetch(url):
        with urlopen(url,timeout=15) as response:
            if response.geturl()!=url:
                raise ValueError('Catalog redirected during observation')
            return response.read(8*1024*1024+1)
    def receipts(keys):
        proc=subprocess.run(['docker','exec','-i',catalog_runtime,'python','-B','-c',RECEIVER],
                            input=json.dumps(keys).encode(),capture_output=True,timeout=25,check=True)
        return json.loads(proc.stdout)
    return capture(base,fetch,receipts,lambda:datetime.now(timezone.utc))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',required=True)
    parser.add_argument('--catalog-runtime',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    data=capture_runtime(args.base,args.catalog_runtime)
    publish(args.output,data)
    print(json.dumps({k:len(v) for k,v in data.items()}))


if __name__=='__main__':
    main()
