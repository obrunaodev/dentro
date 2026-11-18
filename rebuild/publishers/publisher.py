"""Store reviewed publisher authority and exact-issue reader qualifications."""
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urljoin, urlparse
from urllib.request import Request, urlopen

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from pypdf import PdfReader
from rebuild.institutions.normalize import verified_legacy_profile
from rebuild.publishers.authority import lock as authority_lock


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def digest(data):
    return sha256(data).hexdigest()


def load_artifacts(policy_path, pdf_path):
    """Read bounded reviewed policy and extract assertions from its PDF bytes."""
    if not isinstance(policy_path, Path) or not policy_path.is_file() or policy_path.stat().st_size > 128_000:
        raise ValueError('Invalid reviewed publisher policy')
    if not isinstance(pdf_path, Path) or not pdf_path.is_file() or not 0 < pdf_path.stat().st_size <= 3_145_728:
        raise ValueError('Invalid retained publication page')
    policy, raw = json.loads(policy_path.read_text()), pdf_path.read_bytes()
    text = extract_page(raw)
    validate(policy, raw, text)
    return policy, raw, text


def normalized(value):
    return ' '.join(value.split())


def portuguese_date(value):
    months = ('janeiro','fevereiro','março','abril','maio','junho','julho','agosto','setembro','outubro','novembro','dezembro')
    return f'{value.day} DE {months[value.month - 1].upper()} DE {value.year}'


def extract_page(raw):
    """Re-extract a single retained source page; cached text is never authoritative."""
    reader = PdfReader(BytesIO(raw), strict=True)
    if len(reader.pages) != 1:
        raise ValueError('Reader evidence must contain exactly one PDF page')
    text = reader.pages[0].extract_text()
    if not isinstance(text, str) or not text.strip():
        raise ValueError('Publication page has no extractable native text')
    return normalized(text)


def fetch_dom_issue(issue_date, act_id, act_title, issuer, *, opener=urlopen):
    """Fetch one issue through the public DOM SPA route and require one matching page."""
    publication = date.fromisoformat(issue_date)
    api = 'https://api-dom.pbh.gov.br/api/v1'
    headers = {'User-Agent':'Mozilla/5.0 Dentro public publication verifier/1.0',
               'Referer':'https://dom-web.pbh.gov.br/', 'Accept':'application/json, application/pdf'}
    def get(url, limit):
        parsed = urlparse(url)
        if parsed.scheme != 'https' or parsed.hostname != 'api-dom.pbh.gov.br':
            raise ValueError('Unreviewed DOM request destination')
        with opener(Request(url, headers=headers), timeout=15) as response:
            if response.status != 200:
                raise ValueError('Official DOM public route did not return 200')
            body = response.read(limit + 1)
        if len(body) > limit:
            raise ValueError('Official DOM response exceeds the reviewed size bound')
        return body
    lookup = json.loads(get(f'{api}/edicoes/buscarpublicacaopordata?data={publication.isoformat()}', 64_000))
    editions = lookup.get('data') if lookup.get('success') is True else None
    matches = [item for item in editions or [] if item.get('dt_publicacao') == publication.isoformat()]
    if len(matches) != 1:
        raise ValueError('Official DOM date lookup did not return one exact edition')
    edition = matches[0]
    summary = json.loads(get(f"{api}/edicoes/{edition['id']}/sumario", 2_000_000))
    def flatten(nodes):
        for node in nodes:
            yield node
            yield from flatten(node.get('filhos', []))
    acts = list(flatten(summary.get('data', []))) if summary.get('success') is True else []
    hits = [item for item in acts if str(item.get('id')) == str(act_id)
            and item.get('descricao') == act_title
            and item.get('orgao', {}).get('nome_orgao') == issuer]
    if len(hits) != 1:
        raise ValueError('Official DOM issue summary does not bind the act to this issuer')
    document = edition.get('documento_jornal', {})
    if document.get('extensao') != 'pdf' or document.get('mimetype') != 'application/pdf':
        raise ValueError('Official DOM issue document is not a PDF')
    if not re.fullmatch('[a-f0-9]{64}', document.get('hash_arquivo', '')):
        raise ValueError('Official DOM issue PDF metadata has no valid SHA-256')
    pdf_url = f"{api}/documentos/{document['nome_minio']}?prefix={document['prefix']}"
    pdf = get(pdf_url, 20_000_000)
    if len(pdf) != int(document['size']) or digest(pdf) != document['hash_arquivo']:
        raise ValueError('Official DOM issue PDF fails metadata size or digest validation')
    reader = PdfReader(BytesIO(pdf), strict=True)
    pages = [(index + 1, page.extract_text() or '') for index, page in enumerate(reader.pages)]
    def tokens(value):
        return re.findall(r'[^\W_]+', value.casefold())
    required = [tokens(act_title), tokens(issuer)]
    def contains_tokens(text, phrase):
        words = tokens(text)
        return any(words[index:index + len(phrase)] == phrase for index in range(len(words)))
    matching = [(index, text) for index, text in pages
                if all(contains_tokens(text, phrase) for phrase in required)]
    if len(matching) != 1:
        raise ValueError('Official DOM issue text does not contain one unique issuer-and-act page')
    page_number, text = matching[0]
    page_bytes = reader.pages[page_number - 1]
    writer = __import__('pypdf').PdfWriter()
    writer.add_page(page_bytes)
    output = BytesIO()
    writer.write(output)
    return {'edition':edition,'summary_act':hits[0],'edition_pdf_digest':digest(pdf),
            'edition_pdf_size':len(pdf),'page':page_number,'page_pdf':output.getvalue(),
            'page_text':normalized(text)}


def municipal_page_receipt(issue_date, act_id, act_title, issuer, evidence_dir, *, opener=urlopen):
    """Write a bounded, provenance-bearing C2.2 exact-page receipt from public DOM routes."""
    result = fetch_dom_issue(issue_date, act_id, act_title, issuer, opener=opener)
    output_dir = Path(evidence_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f"act-{act_id}-page-{result['page']}.pdf"
    path = output_dir / filename
    path.write_bytes(result['page_pdf'])
    metadata = result['edition']['documento_jornal']
    receipt = {'state':'page_text_match','issuer':issuer,'act_id':act_id,'act_identifier':act_title,
               'publication_date':issue_date,'edition_id':result['edition']['id'],
               'edition_pdf_name':metadata['nome_original'],'edition_pdf_size':result['edition_pdf_size'],
               'edition_pdf_digest':result['edition_pdf_digest'],'page_number':result['page'],
               'page_pdf':filename,'page_digest':digest(result['page_pdf']),
               'source_urls':[f"https://api-dom.pbh.gov.br/api/v1/edicoes/buscarpublicacaopordata?data={issue_date}",
                   f"https://api-dom.pbh.gov.br/api/v1/edicoes/{result['edition']['id']}/sumario",
                   f"https://api-dom.pbh.gov.br/api/v1/documentos/{metadata['nome_minio']}?prefix={metadata['prefix']}"]}
    (output_dir / f'act-{act_id}-page-receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
    return receipt


def municipal_page_receipt(issue_date, act_id, act_title, issuer, evidence_dir, *, opener=urlopen):
    """Write a bounded, provenance-bearing C2.2 exact-page receipt from public DOM routes."""
    result = fetch_dom_issue(issue_date, act_id, act_title, issuer, opener=opener)
    output_dir = Path(evidence_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = f"act-{act_id}-page-{result['page']}.pdf"
    path = output_dir / filename
    path.write_bytes(result['page_pdf'])
    receipt = {'state':'page_text_match','issuer':issuer,'act_id':act_id,'act_identifier':act_title,
               'publication_date':issue_date,'edition_id':result['edition']['id'],
               'edition_pdf_name':result['edition']['documento_jornal']['nome_original'],
               'edition_pdf_size':result['edition_pdf_size'],'edition_pdf_digest':result['edition_pdf_digest'],
               'page_number':result['page'],'page_pdf':filename,'page_digest':digest(result['page_pdf']),
               'source_urls':[f"https://api-dom.pbh.gov.br/api/v1/edicoes/buscarpublicacaopordata?data={issue_date}",
                   f"https://api-dom.pbh.gov.br/api/v1/edicoes/{result['edition']['id']}/sumario",
                   f"https://api-dom.pbh.gov.br/api/v1/documentos/{result['edition']['documento_jornal']['nome_minio']}?prefix={result['edition']['documento_jornal']['prefix']}"]}
    (output_dir / f'act-{act_id}-page-receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
    return receipt


def validate(policy, raw, text):
    """Bind reviewed issuer, act, publication locator and date to source bytes."""
    if not isinstance(policy, dict) or policy.get('schema_version') != 1:
        raise ValueError('Unsupported publisher policy')
    institution, relationship, reader = (policy.get(key) for key in ('institution', 'relationship', 'reader'))
    if not all(isinstance(value, dict) for value in (institution, relationship, reader)):
        raise ValueError('Incomplete publisher policy')
    for key in ('institution_id', 'directory_scope_key', 'directory_provider', 'directory_native_id', 'directory_policy_digest'):
        if not isinstance(institution.get(key), str) or not institution[key]:
            raise ValueError('Invalid reviewed directory anchor')
    if not re.fullmatch('[a-f0-9]{64}', institution['directory_policy_digest']):
        raise ValueError('Invalid reviewed directory policy digest')
    if (relationship.get('effective_from') != reader.get('publication_date')
            or relationship.get('effective_until') != reader.get('publication_date')):
        raise ValueError('Publisher authority bounds must match the single observed issue date')
    source_url = reader.get('source_url')
    parsed = urlparse(source_url or '')
    query = parse_qs(parsed.query)
    publisher_host = urlparse(relationship.get('publisher_url', '')).hostname
    locator = reader.get('source_locator')
    if not isinstance(locator, dict):
        raise ValueError('Official issue locator policy is required')
    page = query.get(locator.get('page_query_key'), [])
    publication = date.fromisoformat(reader.get('publication_date', ''))
    act_date = date.fromisoformat(reader.get('act_date', ''))
    if (parsed.scheme != 'https' or parsed.hostname != publisher_host
            or page != [str(reader.get('page'))]
            or query.get(locator.get('date_query_key')) != [publication.strftime('%d/%m/%Y')]
            or relationship.get('publisher_name') != reader.get('gazette_name')):
        raise ValueError('Issue date or page differs from the official source locator')
    assertions = reader.get('required_text')
    if not isinstance(assertions, list) or len(assertions) < 2:
        raise ValueError('Issuer and act assertions are required')
    required = normalized(text)
    if (normalized(reader['act_identifier']).casefold() not in normalized(assertions[0]).casefold()
            or portuguese_date(act_date).casefold() not in normalized(assertions[0]).casefold()
            or not any(normalized(reader['issuing_authority']).casefold() in normalized(assertion).casefold()
                       for assertion in assertions)):
        raise ValueError('Reviewed act assertions do not bind issuer, identifier and act date together')
    publication_assertion = reader.get('publication_assertion')
    if (not isinstance(publication_assertion,str)
            or portuguese_date(publication).casefold() not in normalized(publication_assertion).casefold()
            or normalized(publication_assertion).casefold() not in required.casefold()):
        raise ValueError('Publication date assertion is absent from extracted source bytes')
    checks = [reader.get('issuing_authority'), reader.get('act_identifier'),
              portuguese_date(act_date), *assertions]
    if any(not isinstance(item, str) or normalized(item).casefold() not in required.casefold() for item in checks):
        raise ValueError('Act, issuer or date assertion is absent from extracted source bytes')
    if digest(raw) != reader.get('page_digest'):
        raise ValueError('Publication page digest differs from reviewed evidence')
    if not isinstance(reader.get('section_assertion'), str) or normalized(reader['section_assertion']).casefold() not in required.casefold():
        raise ValueError('Publication section is not established by source bytes')
    return digest(raw)


def _membership_matches(evidence, source_documents, directory, native, roster_name, seed_name):
    documents = {doc['source_key']:doc for doc in source_documents}
    primary = documents.get(evidence['source_key'],{})
    locator = evidence['locator']
    matches = []
    for membership in locator.get('membership',[]):
        selector = membership['selector']
        href = selector.get('attrs',{}).get('href')
        if (documents.get(membership['source_key'],{}).get('url')==directory and selector.get('tag')=='a'
                and isinstance(href,str) and href and urljoin(directory,href)==native):
            matches.append((membership,href))
    if len(matches)!=1:
        return False
    membership,href = matches[0]
    if 'https_upgrade_source_key' not in membership:
        return primary.get('url')==native
    key = membership['https_upgrade_source_key']
    return (locator.get('canonical_link') is True and roster_name==seed_name
            and key not in (evidence['source_key'],membership['source_key'])
            and verified_legacy_profile(href,primary,documents.get(key)))


def current_anchor(connection, policy):
    """Require the latest successful C1 check and exact row under its reviewed rules."""
    institution = policy['institution']
    latest = connection.execute('''SELECT c.outcome,c.revision,c.policy_digest,r.policy->>'provider',r.policy->>'url'
        FROM public.dentro_iaia_directory_check c
        LEFT JOIN public.dentro_iaia_directory_revision r ON r.revision=c.revision
        WHERE c.scope_key=%s ORDER BY c.retrieved_at DESC,(c.outcome='unresolved') DESC,c.check_id DESC LIMIT 1''',
        (institution['directory_scope_key'],)).fetchone()
    if (not latest or latest[0] != 'observed' or latest[1] is None
            or latest[2].strip() != institution['directory_policy_digest'] or latest[3] != institution['directory_provider']):
        raise ValueError('Current directory check is failed, stale or outside the reviewed policy')
    member = connection.execute('''SELECT institution_id,name FROM public.dentro_iaia_directory_member
        WHERE revision=%s AND native_id=%s''', (latest[1], institution['directory_native_id'])).fetchone()
    if not member:
        raise ValueError('Reviewed institution is absent from the latest directory roster')
    expected_member = 'institution:' + digest((institution['directory_provider'] + '\0' + institution['directory_native_id']).encode())
    if member[0] != expected_member:
        raise ValueError('Directory member identity differs from the reviewed provider key')
    seeded = connection.execute('''SELECT i.name,i.evidence,s.source_documents
        FROM public.dentro_iaia_institution i JOIN public.dentro_iaia_institution_snapshot s
        ON s.snapshot_digest=i.last_snapshot WHERE i.institution_id=%s''',
                                (institution['institution_id'],)).fetchone()
    if not seeded or seeded[0] != institution['name']:
        raise ValueError('Reviewed directory institution identity is unavailable')
    if not _membership_matches(seeded[1],seeded[2],latest[4],institution['directory_native_id'],member[1],seeded[0]):
        raise ValueError('C1 directory-to-institution membership proof is missing or ambiguous')
    return latest[1]


def qualify(connection, policy, raw, text):
    """Atomically retain exact issuer relationship and single-issue reader proof."""
    if not isinstance(connection, psycopg.Connection):
        raise ValueError('An iaia PostgreSQL connection is required')
    validate(policy, raw, text)
    with connection.transaction():
        identity = connection.execute("SELECT current_database(),current_user,current_setting('server_version_num')::int").fetchone()
        if identity[:2] != ('dentro_iaia', 'dentro_iaia_app') or not 160000 <= identity[2] < 170000:
            raise ValueError('Isolated iaia PostgreSQL 16 application role required')
        authority_lock(connection, policy, write=True)
        revision = current_anchor(connection, policy)
        page_digest = digest(raw)
        stored = connection.execute('''INSERT INTO public.dentro_iaia_institution_document(document_digest,raw_body)
            VALUES (%s,%s) ON CONFLICT (document_digest) DO NOTHING RETURNING raw_body''',
            (page_digest, raw)).fetchone()
        if stored is None:
            stored = connection.execute('SELECT raw_body FROM public.dentro_iaia_institution_document WHERE document_digest=%s',
                                        (page_digest,)).fetchone()
        if not stored or bytes(stored[0]) != raw:
            raise ValueError('Stored content bytes do not match their SHA-256 address')
        policy_digest = digest(canonical(policy))
        relationship_id = digest(canonical({'policy_digest':policy_digest,'directory_revision':revision}))
        connection.execute('''INSERT INTO public.dentro_iaia_publisher_relationship
            (relationship_id,institution_id,publisher_key,publisher_name,publisher_url,act_scope,effective_from,
             effective_until,authority_evidence_digest,authority_evidence,directory_scope_key,directory_revision,
             directory_native_id,reviewed_policy_digest)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (relationship_id,policy['institution']['institution_id'],policy['relationship']['publisher_key'],
             policy['relationship']['publisher_name'],policy['relationship']['publisher_url'],
             policy['relationship']['act_scope'],policy['relationship']['effective_from'],
             policy['relationship']['effective_until'],page_digest,Jsonb(policy['relationship']['authority_evidence']),
             policy['institution']['directory_scope_key'],revision,policy['institution']['directory_native_id'],policy_digest))
        reader = policy['reader']
        qualification_id = digest(canonical({'relationship_id':relationship_id,'reader':reader}))
        connection.execute('''INSERT INTO public.dentro_iaia_reader_qualification
            (qualification_id,relationship_id,issuing_authority,act_identifier,act_date,publication_date,gazette_name,
             section,page,page_digest,evidence,qualification_kind,observed_from,observed_until)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'exact_issue',%s,%s) ON CONFLICT DO NOTHING''',
            (qualification_id,relationship_id,reader['issuing_authority'],reader['act_identifier'],reader['act_date'],
             reader['publication_date'],reader['gazette_name'],reader['section'],reader['page'],page_digest,
             Jsonb({'source_url':reader['source_url'],'reextracted_with':'pypdf','assertions':reader['required_text']}),
             reader['publication_date'],reader['publication_date']))
    return {'relationship_id':relationship_id,'qualification_id':qualification_id,'directory_revision':revision,
            'page_digest':page_digest,'qualification_kind':'exact_issue'}


def qualification_report(connection, policy):
    """Read immutable issue history in one consistent, read-only transaction."""
    if connection.info.transaction_status == TransactionStatus.IDLE:
        with connection.transaction():
            connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            return _qualification_report(connection,policy)
    return _qualification_report(connection,policy)


def load_municipal_artifacts(policy_path):
    """Load and validate retained official DOM act records for the bounded municipal policy."""
    if not isinstance(policy_path, Path) or not policy_path.is_file() or policy_path.stat().st_size > 128_000:
        raise ValueError('Invalid municipal publisher policy')
    policy = json.loads(policy_path.read_text())
    if policy.get('schema_version') != 1:
        raise ValueError('Unsupported municipal publisher policy')
    publisher = policy.get('publisher', {})
    if (publisher.get('publisher_key') != 'diario-oficial-de-belo-horizonte'
            or urlparse(publisher.get('publisher_url', '')).hostname != 'dom-web.pbh.gov.br'
            or urlparse(publisher.get('api_url', '')).hostname != 'api-dom.pbh.gov.br'):
        raise ValueError('Unreviewed municipal publisher endpoint')
    results = []
    for institution in publisher.get('observed_institutions', []):
        if len(institution.get('acts', [])) != 1:
            raise ValueError('Each municipal observation requires one reviewed act')
        act_id = institution['acts'][0]
        path = policy_path.parent.parent.parent / 'docs/verification/dentro-rebuild/evidence/c22-shared-municipal-publisher' / f'act-{act_id}.json'
        raw = path.read_bytes()
        if len(raw) > 128_000:
            raise ValueError('DOM act body exceeds reviewed size bound')
        payload = json.loads(raw)
        body = payload.get('data', {})
        body_digest = sha256(body.get('conteudo_html', '').encode()).hexdigest()
        document = body.get('documento_ato', {})
        issuer = body.get('orgao', {})
        expected_name = institution['name']
        act_date = date.fromisoformat(institution['act_date'])
        publication_date = date.fromisoformat(institution['publication_date'])
        if (publication_date.isoformat() > publisher['observed_until']
                or publication_date.isoformat() < publisher['observed_from']
                or act_date > publication_date
                or body.get('dt_criacao', '')[:10] != act_date.isoformat()):
            raise ValueError('DOM act and publication observation dates do not match reviewed policy')
        if (payload.get('success') is not True or body.get('id') != int(act_id)
                or body.get('edicao_id') != institution.get('edition_id')
                or issuer.get('nome_orgao') != institution.get('issuer_name')
                or (issuer.get('poder') == 'E') != (institution['directory_provider'] == 'pbh')
                or body.get('titulo_ato') != institution.get('act_identifier')
                or document.get('hash_arquivo') != body_digest):
            raise ValueError('DOM act issuer, identity, scope or publisher body digest mismatch')
        results.append((institution, raw, body, body_digest,
                        f"{publisher['api_url']}/edicoes/atos/{act_id}/publicado"))
    if len(results) != 2:
        raise ValueError('Two distinct municipal institutions are required')
    return policy, results


def qualify_municipal_records(connection, policy, records):
    """Atomically store exact DOM act-record observations without implying page-level reading."""
    if not isinstance(connection, psycopg.Connection):
        raise ValueError('An iaia PostgreSQL connection is required')
    policy_digest = digest(canonical(policy))
    stored_ids = []
    with connection.transaction():
        identity = connection.execute("SELECT current_database(),current_user,current_setting('server_version_num')::int").fetchone()
        if identity[:2] != ('dentro_iaia', 'dentro_iaia_app') or not 160000 <= identity[2] < 170000:
            raise ValueError('Isolated iaia PostgreSQL 16 application role required')
        for institution, raw, body, body_digest, source_url in records:
            identity_row = connection.execute('SELECT name FROM public.dentro_iaia_institution WHERE institution_id=%s',
                                              (institution['institution_id'],)).fetchone()
            if not identity_row or identity_row[0] != institution['name']:
                raise ValueError('Reviewed issuer institution seed is missing or changed')
            source_digest = digest(raw)
            stored = connection.execute('''INSERT INTO public.dentro_iaia_institution_document(document_digest,raw_body)
                VALUES (%s,%s) ON CONFLICT (document_digest) DO NOTHING RETURNING raw_body''',
                (source_digest, raw)).fetchone()
            if stored is None:
                stored = connection.execute('SELECT raw_body FROM public.dentro_iaia_institution_document WHERE document_digest=%s',
                                            (source_digest,)).fetchone()
            if not stored or bytes(stored[0]) != raw:
                raise ValueError('Stored official DOM act bytes fail digest address verification')
            observation = {'policy_digest':policy_digest,'institution_id':institution['institution_id'],
                           'act':body['id'],'source_digest':source_digest}
            observation_id = digest(canonical(observation))
            connection.execute('''INSERT INTO public.dentro_iaia_municipal_act_reader
                (observation_id,institution_id,publisher_key,publisher_name,act_identifier,issuing_authority,
                 act_date,publication_date,edition_id,reader_medium,source_url,source_digest,publisher_body_digest,
                 authority_basis,directory_anchor_status,reviewed_policy_digest,observed_from,observed_until)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'official_act_record',%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING''',
                (observation_id,institution['institution_id'],policy['publisher']['publisher_key'],
                 policy['publisher']['publisher_name'],body['titulo_ato'],body['orgao']['nome_orgao'],
                 institution['act_date'],institution['publication_date'],institution['edition_id'],source_url,
                 source_digest,body_digest,Jsonb({'authority_sources':policy['publisher']['authority_sources'],
                     'basis':policy['publisher']['authority_basis'],'act_scope':institution['act_scope']}),
                 institution['directory_anchor_status'],policy_digest,institution['publication_date'],institution['publication_date']))
            stored_ids.append(observation_id)
    return {'observations':stored_ids,'reader_medium':'official_act_record','page_reader_qualified':False}


def municipal_record_report(connection, policy):
    """Report retained DOM record proofs and current source-policy status."""
    if connection.info.transaction_status == TransactionStatus.IDLE:
        with connection.transaction():
            connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            return _municipal_record_report(connection, policy)
    return _municipal_record_report(connection, policy)


def load_municipal_page_proofs(policy_path, evidence_dir=None):
    """Verify retained DOM edition PDFs, exact-page receipts and act summaries."""
    policy, records = load_municipal_artifacts(policy_path)
    evidence = evidence_dir or policy_path.parent.parent.parent / 'docs/verification/dentro-rebuild/evidence/c22-shared-municipal-publisher'
    proofs = []
    for institution, source_raw, body, _, source_url in records:
        act_id = str(body['id'])
        receipt_path = evidence / f'act-{act_id}-page-receipt.json'
        receipt = json.loads(receipt_path.read_text())
        issue_path = evidence / f"edition-{institution['edition_id']}.pdf"
        issue_raw = issue_path.read_bytes()
        page_path = evidence / receipt['page_pdf']
        page_raw = page_path.read_bytes()
        if (receipt.get('state') != 'page_text_match' or receipt.get('issuer') != institution['issuer_name']
                or str(receipt.get('act_id')) != act_id or receipt.get('act_identifier') != institution['act_identifier']
                or receipt.get('publication_date') != institution['publication_date']
                or receipt.get('edition_id') != institution['edition_id']
                or receipt.get('edition_pdf_size') != len(issue_raw)
                or receipt.get('edition_pdf_digest') != digest(issue_raw)
                or receipt.get('page_digest') != digest(page_raw)):
            raise ValueError('DOM page receipt metadata does not match its retained source bytes')
        summary = json.loads((evidence / f"edition-{institution['edition_id']}-summary.json").read_text())
        lookup = json.loads((evidence / f"edition-{institution['edition_id']}-date-lookup.json").read_text())
        expected_urls = [f"https://api-dom.pbh.gov.br/api/v1/edicoes/buscarpublicacaopordata?data={institution['publication_date']}",
            f"https://api-dom.pbh.gov.br/api/v1/edicoes/{institution['edition_id']}/sumario"]
        metadata = lookup.get('data', [{}])[0].get('documento_jornal', {})
        expected_document_url = f"https://api-dom.pbh.gov.br/api/v1/documentos/{metadata.get('nome_minio')}?prefix={metadata.get('prefix')}"
        act_source = json.loads((evidence / f'act-{act_id}.json').read_text())
        if (act_source.get('data', {}).get('edicao_id') != institution['edition_id'] or not isinstance(receipt.get('source_urls'),list)
                or len(receipt['source_urls']) != 3 or receipt['source_urls'][:2] != expected_urls
                or receipt['source_urls'][2] != expected_document_url
                or receipt.get('edition_pdf_digest') != metadata.get('hash_arquivo')
                or receipt.get('edition_pdf_size') != int(metadata.get('size', 0))
                or receipt.get('edition_pdf_name') != metadata.get('nome_original')):
            raise ValueError('DOM page receipt source URLs do not match the reviewed issue and act')
        if not lookup.get('success') or not any(item.get('id') == institution['edition_id'] and
                item.get('dt_publicacao') == institution['publication_date'] for item in lookup.get('data', [])):
            raise ValueError('DOM issue date lookup does not bind the reviewed edition')
        nodes = list(_flatten_dom_nodes(summary.get('data', []))) if summary.get('success') is True else []
        matching = [item for item in nodes if str(item.get('id')) == act_id
                    and item.get('descricao') == institution['act_identifier']
                    and item.get('orgao', {}).get('nome_orgao') == institution['issuer_name']]
        if len(matching) != 1 or int(body['edicao_id']) != institution['edition_id']:
            raise ValueError('DOM issue summary does not bind this act and issuer to the edition')
        issue = PdfReader(BytesIO(issue_raw), strict=True)
        if len(issue.pages) < receipt['page_number']:
            raise ValueError('DOM page receipt points beyond the retained issue')
        page_text = normalized(issue.pages[receipt['page_number'] - 1].extract_text() or '')
        if not page_text or page_digest_from_issue(issue, receipt['page_number']) != digest(page_raw):
            raise ValueError('Retained page PDF does not match the cited full issue page')
        def contains_phrase(phrase):
            words, expected = re.findall(r'[^\W_]+', page_text.casefold()), re.findall(r'[^\W_]+', phrase.casefold())
            return any(words[index:index + len(expected)] == expected for index in range(len(words)))
        if not all(contains_phrase(phrase) for phrase in (institution['issuer_name'],institution['act_identifier'])):
            raise ValueError('Retained issue page does not establish issuer and act text')
        proofs.append({'institution':institution,'receipt':receipt,'source_url':source_url,'source_raw':source_raw,
                       'page_raw':page_raw,'page_text':page_text})
    return policy, proofs


def _flatten_dom_nodes(nodes):
    for node in nodes:
        yield node
        yield from _flatten_dom_nodes(node.get('filhos', []))


def page_digest_from_issue(issue, page_number):
    writer = __import__('pypdf').PdfWriter()
    writer.add_page(issue.pages[page_number - 1])
    output = BytesIO()
    writer.write(output)
    return digest(output.getvalue())


def qualify_municipal_page_proofs(connection, policy, proofs):
    """Persist verified page proofs without asserting C1.3 directory membership."""
    if not isinstance(connection, psycopg.Connection):
        raise ValueError('An iaia PostgreSQL connection is required')
    policy_digest = digest(canonical(policy))
    result = []
    with connection.transaction():
        identity = connection.execute("SELECT current_database(),current_user,current_setting('server_version_num')::int").fetchone()
        if identity[:2] != ('dentro_iaia', 'dentro_iaia_app') or not 160000 <= identity[2] < 170000:
            raise ValueError('Isolated iaia PostgreSQL 16 application role required')
        for proof in proofs:
            institution, receipt = proof['institution'], proof['receipt']
            act_observation = connection.execute('''SELECT observation_id,reviewed_policy_digest FROM public.dentro_iaia_municipal_act_reader
                WHERE institution_id=%s AND act_identifier=%s AND publication_date=%s ORDER BY checked_at DESC LIMIT 1''',
                (institution['institution_id'],institution['act_identifier'],institution['publication_date'])).fetchone()
            if not act_observation or act_observation[1].strip() != policy_digest:
                raise ValueError('Current municipal act observation is unavailable under this policy')
            for raw in (proof['source_raw'], proof['page_raw']):
                content_digest = digest(raw)
                connection.execute('''INSERT INTO public.dentro_iaia_institution_document(document_digest,raw_body)
                    VALUES (%s,%s) ON CONFLICT (document_digest) DO NOTHING''',(content_digest,raw))
                stored = connection.execute('SELECT raw_body FROM public.dentro_iaia_institution_document WHERE document_digest=%s',
                                            (content_digest,)).fetchone()
                if not stored or bytes(stored[0]) != raw:
                    raise ValueError('Stored municipal page evidence fails content digest verification')
            proof_id = digest(canonical({'observation_id':act_observation[0],'policy_digest':policy_digest,
                'source_digest':digest(proof['source_raw']),'edition_pdf_digest':receipt['edition_pdf_digest'],
                'page_digest':receipt['page_digest'],'page':receipt['page_number']}))
            connection.execute('''INSERT INTO public.dentro_iaia_municipal_page_proof
                (proof_id,observation_id,institution_id,act_identifier,issuing_authority,publication_date,edition_id,
                 edition_pdf_digest,edition_pdf_size,page_number,page_digest,page_text,evidence,reviewed_policy_digest,source_digest)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (proof_id,act_observation[0],institution['institution_id'],institution['act_identifier'],institution['issuer_name'],
                 institution['publication_date'],institution['edition_id'],receipt['edition_pdf_digest'],receipt['edition_pdf_size'],
                 receipt['page_number'],receipt['page_digest'],proof['page_text'],Jsonb({'receipt':receipt,'source_url':proof['source_url']}),
                 policy_digest,digest(proof['source_raw'])))
            result.append(proof_id)
    return {'proofs':result,'reader_medium':'official_exact_issue_page','page_reader_qualified':True}


def _municipal_record_report(connection, policy):
    expected = digest(canonical(policy))
    gap_path = Path(__file__).with_name('municipal_access_gap.json')
    access_gap = json.loads(gap_path.read_text()) if gap_path.is_file() else None
    reader_status = policy.get('reader_status', {})
    rows = connection.execute('''SELECT observation_id,institution_id,publisher_key,publisher_name,act_identifier,
            issuing_authority,act_date,publication_date,edition_id,reader_medium,source_digest,publisher_body_digest,
            directory_anchor_status,reviewed_policy_digest,checked_at
            FROM public.dentro_iaia_municipal_act_reader ORDER BY publication_date,institution_id''').fetchall()
    result = [dict(zip(('observation_id','institution_id','publisher_key','publisher_name','act_identifier',
            'issuing_authority','act_date','publication_date','edition_id','reader_medium','source_digest',
            'publisher_body_digest','directory_anchor_status','reviewed_policy_digest','checked_at'),row)) for row in rows]
    for row in result:
        row['policy_state'] = 'current' if row['reviewed_policy_digest'].strip() == expected else 'historical_policy'
    latest = {}
    for row in result:
        key = (row['institution_id'], row['publisher_key'], row['act_identifier'], row['publication_date'], row['source_digest'])
        if key not in latest or row['checked_at'] > latest[key]['checked_at']:
            latest[key] = row
    return {'state':'qualified' if latest and all(r['policy_state']=='current' for r in latest.values()) else 'pending_recheck',
            'reader_medium':'official_act_record','page_reader_qualified':False,
            'completion_state':'partial' if reader_status.get('state') != 'page_reader_qualified' or access_gap else 'complete',
            'policy_digest':expected,'access_gap':access_gap,'observations':result}


def municipal_page_proof_report(connection, policy):
    """Expose exact-page proofs only while their reviewed act observations remain current."""
    base = _municipal_record_report(connection, policy)
    expected = digest(canonical(policy))
    rows = connection.execute('''SELECT p.proof_id,p.observation_id,p.institution_id,p.act_identifier,p.issuing_authority,
        p.publication_date,p.edition_id,p.edition_pdf_digest,p.page_number,p.page_digest,p.page_text,
        p.reviewed_policy_digest,p.source_digest,a.checked_at
        FROM public.dentro_iaia_municipal_page_proof p JOIN public.dentro_iaia_municipal_act_reader a USING(observation_id)
        ORDER BY p.publication_date,p.institution_id,p.checked_at''').fetchall()
    current_act = {(row['institution_id'],row['act_identifier'],row['publication_date'],row['source_digest'])
                   for row in base['observations'] if row['policy_state']=='current'}
    proofs = []
    for row in rows:
        values = dict(zip(('proof_id','observation_id','institution_id','act_identifier','issuing_authority','publication_date',
            'edition_id','edition_pdf_digest','page_number','page_digest','page_text','reviewed_policy_digest','source_digest','act_checked_at'),row))
        anchor = (values['institution_id'],values['act_identifier'],values['publication_date'],values['source_digest'])
        values['proof_state'] = 'current_exact_issue_page' if values['reviewed_policy_digest'].strip()==expected and anchor in current_act else 'historical_withheld'
        proofs.append(values)
    current_ids = {row['observation_id'] for row in proofs if row['proof_state']=='current_exact_issue_page'}
    return {'state':'qualified' if len(current_ids)==2 else 'withheld','page_reader_qualified':len(current_ids)==2,
            'reason':None if len(current_ids)==2 else 'Current policy or source act observation does not validate both exact-page proofs',
            'act_reader':base,'proofs':proofs}


def _qualification_report(connection, policy):
    fields = ('relationship_id','publisher_key','publisher_name','act_scope','effective_from','effective_until',
              'directory_revision','reviewed_policy_digest','qualification_id','issuing_authority','act_identifier',
              'act_date','publication_date','gazette_name','section','page','page_digest','qualification_kind','checked_at')
    rows = connection.execute('''SELECT r.relationship_id,r.publisher_key,r.publisher_name,r.act_scope,
        r.effective_from,r.effective_until,r.directory_revision,r.reviewed_policy_digest,
        q.qualification_id,q.issuing_authority,q.act_identifier,q.act_date,q.publication_date,
        q.gazette_name,q.section,q.page,q.page_digest,q.qualification_kind,q.checked_at
        FROM public.dentro_iaia_publisher_relationship r JOIN public.dentro_iaia_reader_qualification q USING (relationship_id)
        WHERE r.institution_id=%s ORDER BY q.publication_date,q.section,q.page,q.checked_at''',
        (policy['institution']['institution_id'],)).fetchall()
    result = [dict(zip(fields,row)) for row in rows]
    if not result:
        return {'institution_id':policy['institution']['institution_id'],'state':'unqualified','qualifications':[]}
    try:
        revision = current_anchor(connection,policy)
    except ValueError as error:
        for row in result:
            row['qualification_state'] = 'historical_withheld'
        return {'institution_id':policy['institution']['institution_id'],'state':'withheld',
                'reason':str(error),'directory_revision':None,'qualifications':result}
    current_digest = digest(canonical(policy))
    for row in result:
        row['qualification_state'] = ('current_exact_issue' if row['reviewed_policy_digest'].strip() == current_digest
                                      else 'historical_policy')
        row['anchor_revalidated_against'] = revision
    state = 'qualified' if any(row['qualification_state']=='current_exact_issue' for row in result) else 'pending_recheck'
    return {'institution_id':policy['institution']['institution_id'],'state':state,
            'directory_revision':revision,'anchor_revalidated':True,'qualification_kind':'exact_issue','qualifications':result}


def main():
    import argparse
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'institutions'))
    from sync import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', type=Path, required=True)
    parser.add_argument('--pdf', type=Path)
    parser.add_argument('--municipal-records', action='store_true')
    parser.add_argument('--municipal-page-act', type=int)
    parser.add_argument('--municipal-page-proofs', action='store_true')
    parser.add_argument('--report', action='store_true')
    args = parser.parse_args()
    try:
        policy = json.loads(args.policy.read_text())
        if args.municipal_page_proofs:
            if not args.municipal_records or args.municipal_page_act is not None:
                parser.error('--municipal-page-proofs requires --municipal-records')
            if args.report:
                with connect() as connection:
                    result = municipal_page_proof_report(connection,policy)
            else:
                policy, proofs = load_municipal_page_proofs(args.policy)
                with connect() as connection:
                    result = qualify_municipal_page_proofs(connection, policy, proofs)
        elif args.municipal_page_act is not None:
            if not args.municipal_records or args.municipal_page_act not in {493974,494237}:
                parser.error('--municipal-page-act is limited to reviewed DOM acts 493974 and 494237')
            institution = next(item for item in policy['publisher']['observed_institutions']
                               if str(args.municipal_page_act) in item['acts'])
            result = municipal_page_receipt(institution['publication_date'],args.municipal_page_act,
                institution['act_identifier'],institution['issuer_name'],
                Path(__file__).resolve().parents[2] / 'docs/verification/dentro-rebuild/evidence/c22-shared-municipal-publisher')
        else:
            with connect() as connection:
                if args.report:
                    result = (municipal_page_proof_report(connection,policy) if args.municipal_records and args.municipal_page_proofs
                              else municipal_record_report(connection,policy) if args.municipal_records else qualification_report(connection,policy))
                elif args.municipal_records:
                    policy, records = load_municipal_artifacts(args.policy)
                    result = qualify_municipal_records(connection, policy, records)
                else:
                    if args.pdf is None:
                        parser.error('--pdf is required unless --report is selected')
                    _, raw, text = load_artifacts(args.policy,args.pdf)
                    result = qualify(connection,policy,raw,text)
        print(json.dumps(result,sort_keys=True,default=str))
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError, psycopg.Error) as error:
        print(f'Publisher qualification rejected: {type(error).__name__}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
