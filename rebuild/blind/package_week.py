import base64,collections,datetime,gzip,hashlib,html,json,pathlib,re,sys,unicodedata
sys.path.insert(0,str(pathlib.Path(__file__).parent))
from protocol import section_matches, caderno_matches
def arrays(r):
 if r.get('status')!=200:return []
 raw=blob(r).decode('utf8','replace');out=[]
 for encoded in re.findall(r'<script[^>]*type="application/json"[^>]*>(.*?)</script>',raw,re.S):
  try:value=json.loads(encoded)
  except ValueError:continue
  if 'dateUrl' in value:out.append(value)
 return out
import argparse
ARGS=argparse.ArgumentParser()
ARGS.add_argument('--scratch',type=pathlib.Path,required=True)
ARGS.add_argument('--output',type=pathlib.Path,required=True)
ARGS.add_argument('--manifest',type=pathlib.Path,required=True)
OPTIONS=ARGS.parse_args()
P=OPTIONS.scratch
DEST=OPTIONS.output
R=[json.loads(x) for x in (P/'requests.jsonl').read_text().splitlines()]
BYURL={r['url']:r for r in R}
MANIFEST=json.loads(OPTIONS.manifest.read_text())
START=datetime.date.fromisoformat(MANIFEST['publication_window']['start_inclusive'][:10])
END=datetime.date.fromisoformat(MANIFEST['publication_window']['end_exclusive'][:10])
DATES=[(START+datetime.timedelta(days=n)).isoformat() for n in range((END-START).days)]
VOCAB=r'concurso|processo seletivo|provimento|nomeacao|convocacao|homologacao|retificacao|resultado'
def hits(value):
 normalized=unicodedata.normalize('NFD',value)
 normalized=''.join(c for c in normalized if unicodedata.category(c)!='Mn')
 return list(re.finditer(VOCAB,normalized,re.I))
def digest(b):return hashlib.sha256(b).hexdigest()
def blob(r):return (P/'blobs'/r['sha256']).read_bytes()
def text(s):return re.sub(r'\s+',' ',html.unescape(re.sub('<[^>]+>',' ',s))).strip()
def writejsonl(name,rows):
 (DEST/name).write_text(''.join(json.dumps(x,ensure_ascii=False,sort_keys=True)+'\n' for x in rows))
def bh_screened():
 def walk(value):
  if isinstance(value,dict):
   if value.get('tipo')=='A' and hits(value['descricao']):yield value
   for child in value.values():yield from walk(child)
  elif isinstance(value,list):
   for child in value:yield from walk(child)
 for r in R:
  if r['url'].endswith('/sumario') and r.get('status')==200:
   for item in walk(json.loads(blob(r))):yield dict(item=item,request=r)
def candidates():
 out=[];editions={}
 for r in R:
  if 'buscarpublicacaopordata?' in r['url'] and r['status']==200:
   for e in json.loads(blob(r))['data']:editions[e['id']]=(e,r)
 for selected in bh_screened():
  x=selected['item'];r=BYURL.get(f"https://api-dom.pbh.gov.br/api/v1/edicoes/atos/{x['id']}/publicado");body=json.loads(blob(r))['data'] if r and r['status']==200 else None
  eid=int(selected['request']['url'].split('/')[-2]);e,er=editions[eid]
  out.append(dict(lane='bh_municipal',source_id='bh-publication',publication_date=e['dt_publicacao'],title=x['descricao'],issuer=x['orgao']['nome_orgao'],official_url=f"https://dom-web.pbh.gov.br/visualizacao/ato/{x['id']}",publication_id=str(x['id']),edition_id=eid,edition_number=e['numero_edicao'],edition_type=e['tipo_edicao'],excerpt=text(body['conteudo_html'])[:4000] if body else x['descricao'],evidence_sha256=r['sha256'] if body else selected['request']['sha256'],linked_evidence_sha256=[er['sha256'],selected['request']['sha256']],inspection_level='body' if body else 'metadata',candidate_kind='act',admission_status='unlabelled'))
 for eid,(edition,day_request) in editions.items():
  document=edition['documento_jornal'];url=f"https://api-dom.pbh.gov.br/api/v1/documentos/{document['nome_minio']}?prefix={document['prefix']}"
  request=BYURL.get(url);path=P/'decoded'/f"bh-{edition['dt_publicacao']}-{eid}.pdf.json"
  if not request or request.get('status')!=200 or not path.exists():continue
  for page in json.loads(path.read_text()):
   matched=hits(page['text'])
   if not matched:continue
   passages=[page['text'][max(0,m.start()-150):m.start()+500] for m in matched]
   out.append(dict(lane='bh_municipal',source_id='bh-publication',publication_date=edition['dt_publicacao'],title=None,issuer=None,official_url=url,publication_id=f"edition:{eid}:page:{page['page']}",edition_id=eid,page=page['page'],excerpt=passages[0],matching_passages=passages,extracted_page_file=f"pages/{path.name}",evidence_sha256=request['sha256'],inspection_level='body',candidate_kind='page_locator',identity_status='Full-edition residual keyword page; no reliable sumário act association asserted',admission_status='unlabelled'))
 seen=set()
 for r in R:
  if 'leiturajornal?data=' not in r['url']:continue
  for d in arrays(r):
   for x in d['jsonArray']:
    h=x['hierarchyStr'];s=x['title']+' '+x.get('content','');u='https://www.in.gov.br/web/dou/-/'+x['urlTitle']
    if u in seen:continue
    if not hits(s):continue
    seen.add(u);br=BYURL.get(u);article=None
    if br and br.get('status')==200:
     raw=blob(br).decode('utf8','replace');match=re.search(r'<div class="texto-dou">(.*?)</body>',raw,re.S)
     if match:article=text(match.group(1))
    date='-'.join(reversed(x['pubDate'].split('/')))
    out.append(dict(lane='federal',source_id='federal-publication-discovery',publication_date=date,title=x['title'],issuer=h,official_url=u,publication_id=x['urlTitle'],exact_id=x['urlTitle'].rsplit('-',1)[-1],edition_number=x.get('editionNumber'),section=x['pubName'],page=x.get('numberPage'),excerpt=article[:5000] if article else x.get('content',''),evidence_sha256=br['sha256'] if article else r['sha256'],linked_evidence_sha256=[r['sha256']],inspection_level='body' if article else 'metadata',candidate_kind='act',workplace_status='unresolved; issuer geography is not workplace evidence',admission_status='unlabelled'))
 for r in R:
  if r.get('status')!=200 or not ('ObterEdicaoPorDataPublicacao?' in r['url'] or '/Jornal/ObterEdicaoPorId/' in r['url']):continue
  d=json.loads(blob(r))['dados']
  if not d:continue
  a=d['arquivoCadernoPrincipal'];date=d['dataPublicacao'][:10]
  selected_id=next(c['id'] for c in d['cadernos'] if c['descricao']==a['descricaoCaderno'])
  path=P/'decoded'/(f'mg-{date}.pdf.json' if 'ObterEdicaoPorDataPublicacao?' in r['url'] else f'mg-{date}-{selected_id}.pdf.json')
  pages=json.loads(path.read_text())
  for pg in pages:
   matches=hits(pg['text'])
   if not matches:continue
   passages=[pg['text'][max(0,m.start()-150):m.start()+500] for m in matches]
   out.append(dict(lane='mg_state',source_id='mg-publication',publication_date=date,title=None,issuer=None,official_url=r['url'],publication_id=f"{selected_id}:page:{pg['page']}",exact_id=str(selected_id),page=pg['page'],edition=a['descricaoCaderno'],excerpt=passages[0],matching_passages=passages,extracted_page_file=f"pages/{path.name}",evidence_sha256=r['sha256'],inspection_level='body',candidate_kind='page_locator',identity_status='page contains one or more keyword candidates; act title/issuer unavailable in reader metadata',admission_status='unlabelled'))
 return out

def coverage():
 out=[]
 for root in MANIFEST['roots']:
  if root['kind']=='geographic_directory':continue
  scope=root['scope'];lanes=['federal','mg_state'] if scope.startswith('federal_and_mg') else [scope if scope in ['federal','mg_state','bh_municipal'] else 'federal']
  rr=[r for r in R if r['source_id']==root['id']]
  for lane in lanes:
   for date in DATES:
    row=dict(lane=lane,source_id=root['id'],root_id=root['id'],publication_date=date,listing_complete=False,relevance_complete=False,primary_evidence_saved=any(r.get('status')==200 and r.get('bytes',0)>0 for r in rr),evidence_sha256=[],listing_count=None,body_count=None,route_kind=root['kind'],status='partial_directory',reason='Neutral linked institution/index fan-out is bounded; no complete date-qualified institutional publication listing established.')
    if root['id']=='bh-publication':
     day=[r for r in rr if r['url'].endswith('buscarpublicacaopordata?data='+date) and r.get('status')==200]
     if day:
      dr=day[-1];eds=json.loads(blob(dr))['data'];sums=[BYURL.get(f"https://api-dom.pbh.gov.br/api/v1/edicoes/{e['id']}/sumario") for e in eds]
      complete=all(s and s.get('status')==200 for s in sums)
      row.update(status='complete_publisher_listing' if complete else 'partial_publisher_listing',listing_complete=complete,listing_count=len(eds),body_count=sum(1 for r in rr if r.get('status')==200 and '/atos/' in r['url'] and r['url'].endswith('/publicado') and any(str(e['id'])==str(json.loads(blob(r))['data'].get('edicao_id')) for e in eds)),evidence_sha256=[dr['sha256']]+[s['sha256'] for s in sums if s],reason='Exact-day edition response and every returned edition sumário saved; keyword screening is broad metadata, selected act bodies only. Empty editions mean only this publisher/date route is empty.')
    elif root['id']=='mg-publication':
     day=[r for r in rr if r['url'].endswith('ObterEdicaoPorDataPublicacao?dataPublicacao='+date) and r.get('status')==200]
     if day:
      dr=day[-1];d=json.loads(blob(dr))['dados'];identity_ok=not d or d['dataPublicacao'][:10]==date
      ids=[c['id'] for c in d['cadernos']] if d and identity_ok else [];bodies=[dr] if d and identity_ok else []
      for cid in ids[1:]:
       br=BYURL.get(f'https://www.jornalminasgerais.mg.gov.br/api/v1/Jornal/ObterEdicaoPorId/{cid}')
       if br and br.get('status')==200:
        bd=json.loads(blob(br))['dados']
        label=next(c['descricao'] for c in d['cadernos'] if c['id']==cid)
        if caderno_matches(date,cid,label,bd):bodies.append(br)
      row.update(status='complete_publisher_listing' if identity_ok else 'unresolved_date_identity',listing_complete=identity_ok,listing_count=len(ids),body_count=len(bodies),all_listed_bodies_retrieved=identity_ok and len(bodies)==len(ids),evidence_sha256=list(dict.fromkeys([dr['sha256']]+[b['sha256'] for b in bodies])),reason='Exact-day reader enumerates cadernos; body_count and all_listed_bodies_retrieved separately require matching caderno identity and date. Retrieved PDFs saved and text extracted. All cadernos screened with generic vocabulary; candidate rows are page locators, not resolved acts. No complete relevance/admission claim.')
    elif root['id']=='federal-publication-discovery':
     tagged=[r for r in rr if r['url'].endswith('/tags/getTags?date='+date) and r.get('status')==200];sections={};fmt='-'.join(reversed(date.split('-')))
     expected=['DO1','DO2','DO3']
     if tagged:
      tags=json.loads(blob(tagged[-1]))['serializable']['jsonObject'];expected += [key for key,value in tags.items() if value]
     for r in rr:
      if 'leiturajornal?data='+fmt not in r['url']:continue
      for d in arrays(r):
       if d['dateUrl']!=fmt:continue
       sec=r['url'].split('secao=')[-1].upper()
       if not section_matches(sec,d['section']):continue
       sections[sec]=dict(count=len(d['jsonArray']),evidence_sha256=r['sha256'],returned_section=d['section'])
     complete=bool(tagged) and all(sec in sections for sec in expected)
     row.update(status='complete_publisher_listing' if complete else 'partial_publisher_listing',listing_complete=complete,listing_count=sum(v['count'] for v in sections.values()),body_count=sum(1 for c in C if c['lane']=='federal' and c['publication_date']==date and c['inspection_level']=='body'),sections=sections,advertised_sections=expected,evidence_sha256=list(dict.fromkeys([v['evidence_sha256'] for v in sections.values()]+[t['sha256'] for t in tagged])),reason='All three primary section arrays and every extra/special section advertised by exact-day tags are required. Reader JS paginates embedded arrays locally. Full candidate relevance/workplace/admission remains unresolved; only selected body follow-ups.')
    if not row['evidence_sha256']:row['evidence_sha256']=list(dict.fromkeys(r['sha256'] for r in rr if r.get('status')==200 and r.get('sha256')))
    out.append(row)
 return out

if __name__=='__main__':
 DEST.mkdir(parents=True,exist_ok=False);(DEST/'blobs').mkdir(exist_ok=True);(DEST/'pages').mkdir(exist_ok=True)
 C=candidates();writejsonl('candidates.jsonl',C);writejsonl('coverage.jsonl',coverage())
 retained={c['evidence_sha256'] for c in C}
 retained.update(h for c in C for h in c.get('linked_evidence_sha256',[]))
 # Preserve every successful list, directory and route-definition response; omit unrelated article bodies and failure pages.
 for r in R:
  if r.get('status')==200 and '/web/dou/-/' not in r['url'] and r.get('method')!='POST' and r.get('sha256'):retained.add(r['sha256'])
 records=[];plan=[]
 for r in R:
  row=dict(r);row.setdefault('status',None)
  if row.get('method')=='POST':row.update(primary_evidence_saved=False,reason='Anonymous session-token response deliberately omitted; original HTTP status not recorded')
  elif row.get('sha256') in retained:
   relative='blobs/'+row['sha256']+'.gz';(DEST/relative).write_bytes(gzip.compress(blob(row),mtime=0));row.update(primary_evidence_saved=True,stored_path=relative)
  else:row.update(primary_evidence_saved=False,reason='Failure response or unrelated article body omitted; status/size/hash retained')
  records.append(row)
  plan.append({k:row[k] for k in ['source_id','url','parent','method'] if k in row})
 for path in sorted((P/'decoded').glob('*.json')):
  # Full page text stays available so screening is never restricted to a first excerpt.
  (DEST/'pages'/path.name).write_bytes(path.read_bytes())
 writejsonl('requests.jsonl',records)
 (DEST/'replay-plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n')
 (DEST/'screening-rules.json').write_text(json.dumps(dict(vocabulary=VOCAB,screening='Every namespace/caderno; generic accent-normalized text matches, all ambiguous hits unlabelled',body_followups='Initial BH50 and Federal194 metadata-derived follow-ups used broad contextual terms and a nonexhaustive issuer geography priority. These were acquisition scheduling only, not admission or candidate exclusion. Priority retry capped20. See actual request parents/statuses.',institutional_rule='Direct concurso-linked descendants: at most3 per root in observed order; executive directory first3 distinct institution labels sorted accent-insensitively; linked institutional website then first3 concurso links sorted. National directory not exhausted.',alternative='A publisher-only run was rejected because neutral institutional indexes expose additional independent routes; finite fan-out prevents pretending institutional completeness.'),ensure_ascii=False,indent=2)+'\n')
 files=[dict(path=str(f.relative_to(DEST)),bytes=f.stat().st_size,sha256=digest(f.read_bytes())) for f in sorted(DEST.rglob('*')) if f.is_file() and f.name!='freeze.json']
 frozen=dict(version=1,frozen_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),publication_window=MANIFEST['publication_window'],input_manifest_sha256=digest(OPTIONS.manifest.read_bytes()),files=files,implementation_sha256={str(f):digest(f.read_bytes()) for f in pathlib.Path(__file__).parent.glob('*') if f.is_file()},totals=dict(requests=len(records),request_statuses=dict(collections.Counter(str(r['status']) for r in records)),candidates=len(C),candidates_by_lane=dict(collections.Counter(c['lane'] for c in C)),candidate_kinds=dict(collections.Counter(c['candidate_kind'] for c in C)),body_candidates=sum(c['inspection_level']=='body' for c in C)),limitations=['Isolated bounded acquisition, not a continuous production crawler.','Keyword candidates are unlabelled; relevance, hiring regime, federal MG/DF workplace and identity resolution are not established.','Institutional directories are partial even where publisher listings are complete.','MG page locators may contain multiple acts; title/issuer null is deliberate.','Anonymous token and credential headers are not archived.','Remote routes can mutate; frozen bodies support offline audit.'])
 (DEST/'freeze.json').write_text(json.dumps(frozen,ensure_ascii=False,indent=2)+'\n')
 print(json.dumps(frozen['totals'],ensure_ascii=False))
