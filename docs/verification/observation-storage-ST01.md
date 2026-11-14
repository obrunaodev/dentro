# ST01 — Frozen observation storage contract

**Complete: contract and synthetic specification vectors only. No application/schema implementation, database migration, COPY, deployment or running-service change.**

Started **14 November 2026 22:32:14 UTC / 19:32:14 BRT**; hard limit **23:17:14 UTC / 20:17:14 BRT**. Baseline `5d53585` on `codex/v12-pdf-fallbacks`, clean at entry, in `/Users/bruno/projects/dentro-v12-pdf-fallbacks`. The final commit containing this receipt is identified by `git log -1 -- docs/verification/observation-storage-ST01.md`; no self-referential invented commit hash is recorded here.

## Delivered

- `../specs/observation-storage-contract.md`: exact input/format/policy/hash/slot bounds, protected projection, immutable logical schema, storage token, existing transaction paths, nonblocking content-lock extension, errors, capability cutover and compatible rollback.
- `../specs/observation-storage-v1-fixtures.json`: four reproducible synthetic raw-byte recipes, exact template/slot/blob/snapshot expectations and policy descriptor. No production/private document content.
- Policy ID **`41764f4a822216b47f359f4f24916df3de1e475828632178632b37424608f004`**.

No schema number was allocated. The current source maximum remains **60**; ST03 must inspect it again. Existing P12 remains incomplete/on hold. The available historical complete-copy candidate remains subject to **COLD-01/ST16**, not newly certified by this documentation task. No source/candidate database was started or changed.

## Acceptance disposition

| ST01 obligation | Evidence / result |
| --- | --- |
| Freeze raw/blob/policy/snapshot domains and literal/offset format | Contract sections 2–4; golden vectors independently reconstruct and hash exact bytes. |
| Freeze eligible/protected paths; unknown content intact | Exact three eligible paths; all other values protected; named ST00 SQL/semantic exceptions remain mandatory pre-cutover gates. Unknown long fields/object-index lookalikes stay inline in vector 3. |
| Concrete Unicode/escaping/marker fixtures | CRLF, literal Unicode, escaped Unicode/slash/newline/quote/backslash and ordinary `$ref`/storage-looking fields; two-slot UTF-8 byte offsets; 4095/4096-byte boundary. |
| Source/page authority cannot flow through shared bytes | Contract invariant 3, private token/canonical fences and future fixtures F07/F14/F17. Specified, not runtime-tested in ST01. |
| Existing document guards retain inline identity | Protected URL/digest/status/page/decision paths and F08/F16; no trigger disabled or edited. PostgreSQL regression proof belongs to ST03/ST06/ST09. |
| Old/small inline and corrupt referenced behavior | Explicit format table; NULL legacy hash hints keep exact raw-byte CAS; no referenced-template fallback. F09/F10/F15. |
| Existing complete transaction order | Verified generic, typed, derived/gazette, reference-backfill and publication helper sequences, including transitive workspace/link/registry tails, in section 6. No fictitious universal total order. |
| No new blocking storage lock dependency | Snapshot/blob/control acquisitions are try-only; failure aborts whole caller transaction and preserves retry budgets. F12/F13/F19 require real two-connection proof later. |
| Shared/global compatible reader gate | Every process/tool that can see referenced rows must support `observation-storage-v1` or be fenced before the first referenced record. Geography is not assumed to isolate data. |
| Write enforcement and compatible rollback | Persisted revisioned modes plus DB role/guard proof; rollback keeps a storage-capable binary until reverse conversion is complete. F18/F20. |

All **24** named fixture requirements F01–F24 have explicit owner cards. These are future executable acceptance tests; only the four synthetic golden-vector consistency checks below were executed here. No PostgreSQL/application test pass is claimed.

## Verification

Executed from the isolated checkout using only Python standard-library JSON/hash/file operations. The following is the full reproducible contract check; it imports no application code and opens no database/network connection.

```sh
python3 - <<'PY'
import hashlib
import json
from pathlib import Path

base=Path('.')
m=json.loads((base/'docs/specs/observation-storage-v1-fixtures.json').read_text())
def sha(raw): return hashlib.sha256(raw).hexdigest()
def canonical(value): return json.dumps(value,sort_keys=True,ensure_ascii=True,separators=(',',':'),allow_nan=False).encode()
def expand(parts): return ''.join(p if isinstance(p,str) else p['repeat']*p['count'] for p in parts).encode()
def pointer(value,path):
    for part in path.split('/')[1:]:
        part=part.replace('~1','/').replace('~0','~')
        value=value[int(part)] if isinstance(value,list) else value[part]
    return value
assert m['policy_id']==sha(b'dentro:observation-policy:v1\0'+canonical(m['policy']))
for f in m['fixtures']:
    original=b''; template=b''; slots=[]; bodies={}; blobs=[]
    for s in f['segments']:
        if s['kind']=='raw':
            part=expand(s['parts']); original+=part; template+=part
        else:
            literal=expand(s['literal_parts']); assert isinstance(json.loads(literal),str)
            assert m['policy']['minimum_literal_bytes']<=len(literal)<=m['policy']['maximum_literal_bytes']
            key=sha(b'dentro:observation-json-string:v1\0'+literal)
            slots.append(dict(ordinal=len(slots),byte_offset=len(template),json_pointer=s['json_pointer'],blob_sha256=key))
            bodies[key]=literal
            blobs.append(dict(blob_sha256=key,literal_bytes=len(literal),literal_sha256_without_domain=sha(literal)))
            original+=literal; template+=b'null'
    e=f['expected']; assert len(original)==e['original_bytes'] and sha(original)==e['original_sha256']
    assert len(template)==e['template_bytes'] and sha(template)==e['template_sha256']
    assert slots==e['slots'] and blobs==e['blobs'] and len(slots)==e['slot_count']
    assert len(canonical(slots))<=m['policy']['maximum_manifest_bytes']
    reconstructed=b''; cursor=0; parsed_template=json.loads(template); parsed_original=json.loads(original)
    for s in slots:
        offset=s['byte_offset']; assert template[offset:offset+4]==b'null'
        assert pointer(parsed_template,s['json_pointer']) is None
        assert pointer(parsed_original,s['json_pointer'])==json.loads(bodies[s['blob_sha256']])
        reconstructed+=template[cursor:offset]+bodies[s['blob_sha256']]; cursor=offset+4
    reconstructed+=template[cursor:]; assert reconstructed==original
    if slots:
        descriptor=dict(format_version=2,codec_version=1,policy_id=m['policy_id'],original_sha256=sha(original),original_bytes=len(original),template_sha256=sha(template),template_bytes=len(template),slots=slots)
        assert descriptor==e['snapshot_descriptor']
        assert sha(b'dentro:observation-snapshot:v1\0'+canonical(descriptor))==e['snapshot_id']
        assert template.decode()==e['template_text'] and e['storage_version']==2
    else:
        assert e['storage_version']==1 and e['snapshot_id'] is None and e['snapshot_descriptor'] is None
    if f['name']=='unicode-escaping':
        assert b'\r\n' in original and b'\\u00e9' in original and b'\\/' in original and b'\\n' in original
        assert parsed_original['$ref']['snapshot_id']=='ordinary'
    if f['name']=='two-slots':
        assert all(s['byte_offset']!=len(template[:s['byte_offset']].decode()) for s in slots)
    if f['name']=='below-threshold-unknown-preserved':
        assert len(json.dumps(parsed_original['act_text']).encode())==4095
        assert len(parsed_original['notes'])==5000 and len(parsed_original['documents']['0']['pages']['0']['text'])==5000
    print('PASS vector:',f['name'],'bytes='+str(len(original)),'slots='+str(len(slots)))
index=json.loads((base/'docs/verification/observation-storage-baseline-matrix.json').read_text())
hashes={}
for entry in index['boundaries']:
    path=entry['path']; expected=entry['source_sha256']
    assert path not in hashes or hashes[path]==expected
    hashes[path]=expected
for path,expected in hashes.items(): assert sha((base/path).read_bytes())==expected,path
assert len(hashes)==47
print('PASS ST00 source hashes: 47 files unchanged')
print('PASS contract policy:',m['policy_id'])
PY
```

Verbatim output (exit 0):

```text
PASS vector: unicode-escaping bytes=4221 slots=1
PASS vector: two-slots bytes=8694 slots=2
PASS vector: below-threshold-unknown-preserved bytes=14165 slots=0
PASS vector: at-threshold bytes=4109 slots=1
PASS ST00 source hashes: 47 files unchanged
PASS contract policy: 41764f4a822216b47f359f4f24916df3de1e475828632178632b37424608f004
```

Re-executing the command from this receipt reproduced the output exactly (exit 0). A separate check confirmed F01–F24 occur once in order and every assigned ST owner exists in the plan; output: `PASS receipt reproduces exact output; F01-F24 owners exist in plan`. Contract checks completed at **22:53:38 UTC / 19:53:38 BRT**, **21 minutes 24 seconds** after entry, within the 45-minute limit.

`git diff --cached --check` exited 0 with no output. Final staged scope is limited to the three new ST01 documentation/vector files; no prior draft is edited. The source hash check verifies that the reviewed ST00 code still matches, not that future PostgreSQL constraints or concurrency behavior already work.

## Decision review and remaining gates

Strongest simpler alternative was whole-payload deduplication/LZ4; it misses repeated text in otherwise different snapshots. A blocking content-store hierarchy was also rejected because typed listing and derived writers acquire discovery locks on opposite sides of the observation insertion. The contract uses nonblocking storage acquisitions and preserves the existing semantic transaction paths; this still requires ST04/ST06/ST14 regression proof.

No application/validation/ownership algorithm or threshold was changed. The next implementation cards remain ST02 (codec) and ST03 (additive schema), then their shared ST04 store. Contract fixtures do not authorize their implementation in this turn or activation of normalized writes. ST16–ST21 still own full-copy qualification, preservation/recovery/rollback and release evidence.
