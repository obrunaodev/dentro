"""Qualify a reviewed authorization act and dated employer notices, without admitting a contest."""
from datetime import date, datetime, timedelta, timezone
import re
from urllib.parse import parse_qs, urljoin

from pypdf.errors import PyPdfError
from rebuild.events.authorization_route import KIND, SECONDS, replay
from rebuild.events.proof import normalized
from rebuild.core.encoding import digest
from rebuild.core.urls import source_url
from rebuild.publishers.publisher import extract_page, portuguese_date


def _has(text, fragments):
    if not all(normalized(fragment) in text for fragment in fragments):
        raise ValueError('Reviewed authorization assertion differs from native evidence')


def _region(page, key):
    matches = [r for r in page.elements if r['attrs'].get('id') == key]
    if len(matches) != 1 or matches[0]['ambiguous']:
        raise ValueError('Reviewed HTML content region is absent or ambiguous')
    return normalized(' '.join(matches[0]['parts']))


def _act(act, record):
    if (act['banca_review'] != 'no_external_banca_named_in_complete_act_and_annex'
            or record['sha256'] != act['reviewed_page_sha256']):
        raise ValueError('Exact reviewed gazette page changed')
    text = normalized(extract_page(record['raw']))
    published = date.fromisoformat(act['publication_date'])
    act_date = date.fromisoformat(act['act_date'])
    locator = source_url(record['url'])
    if locator.hostname != 'pesquisa.in.gov.br' or locator.path != '/imprensa/servlet/INPDFViewer':
        raise ValueError('Unsupported DOU page origin')
    query = parse_qs(locator.query)
    if act_date > published or query.get('data') != [published.strftime('%d/%m/%Y')] or query.get('pagina') != [str(act['page'])]:
        raise ValueError('Gazette locator or act date differs')
    _has(text, [act['edition'], act['section'], portuguese_date(published), act['verification_code']])
    heading = normalized(f"{act['identifier']}, de {portuguese_date(act_date)}")
    _has(text, [act['issuer'] + ' ' + act['issuer_unit'] + ' ' + heading])
    end = normalized(act['next_heading'])
    if text.count(heading) != 1 or text.count(end) != 1 or text.index(heading) >= text.index(end):
        raise ValueError('Complete act boundary is absent or ambiguous')
    # A negative designation finding is reviewed over this exact signed act and annex.
    # Presence of an authorization phrase, or absence of a list of banca names, cannot prove it.
    scope = text[text.index(heading):text.index(end)].strip()
    operative = normalized(act['operative_clause'])
    if not operative.startswith(normalized('Art. 1º Fica autorizada a realização de concurso público para o provimento de ')) or normalized(act['beneficiary']) not in operative:
        raise ValueError('Operative article must authorize a concurso for this employer')
    _has(scope, [act['process'], act['beneficiary'], act['operative_clause'], act['responsibility_clause'],
                 act['effective_clause'], act['signatory'] + ' ANEXO'])
    if digest(scope.encode()) != act['reviewed_act_sha256']:
        raise ValueError('Complete reviewed act and annex changed')
    return scope


def _qualify(policy, records, pages):
    spec = policy['authorization']
    if policy['publication_reader'] != 'dou-single-page-mgi-authorization-v1':
        raise ValueError('Unsupported authorization publication reader')
    publication = policy['publication_source']
    text = _act(spec, records[publication])
    roles = spec['roles']
    total = _vacancies(text, roles)
    contents = _reviewed_html(policy, pages)
    notices = _notices(policy, records, pages, contents)
    effective = ('entra em vigor na data de sua publicação' in normalized(spec['effective_clause']))
    return {'act_identifier': spec['identifier'], 'act_date': spec['act_date'], 'publication_date': spec['publication_date'],
            'effective_date': spec['publication_date'] if effective else None, 'gazette': 'Diário Oficial da União',
            'edition': spec['edition'], 'section': spec['section'], 'page': spec['page'], 'act_source': publication,
            'beneficiary': spec['beneficiary'], 'roles': [{k: r[k] for k in ('name', 'vacancies')} for r in roles],
            'total_vacancies_authorized': total, 'banca_at_issuance': 'not_named_in_act', 'banca': None, 'banca_route': None,
            'reviewed_follow_up': notices, 'last_notice_publication_date': max((n['publication_date'] for n in notices), default=None),
            'external_banca_in_reviewed_sources': 'no_designation_evidenced' if notices else 'unassessed_after_issuance',
            'current_banca': 'unknown', 'workplace_ufs': None, 'career_group_eligibility': None}


def _vacancies(text, roles):
    if not isinstance(roles, list) or not 1 <= len(roles) <= 32:
        raise ValueError('Bounded authorized role rows required')
    for role in roles:
        _has(text, [role['name'] + ' ' + role['annex_numbers']])
        if type(role['vacancies']) is not int or role['vacancies'] <= 0 or role['annex_numbers'].split()[-1] != '.' + str(role['vacancies']):
            raise ValueError('Vacancies differ from the role-specific annex row')
    if len({r['name'] for r in roles}) != len(roles):
        raise ValueError('Duplicate authorized role')
    total = sum(r['vacancies'] for r in roles)
    if not text.endswith('.' + str(total)):
        raise ValueError('Role sum differs from the annex total')
    return total


def _reviewed_html(policy, pages):
    reviews = policy['html_reviews']
    event, release = policy['event_source'], policy['publication_link_source']
    if event == release or not {event, release} <= reviews.keys():
        raise ValueError('Separate employer and publishing authority evidence required')
    contents = {}
    for key, review in reviews.items():
        contents[key] = _region(pages[key], review['region'])
        if not isinstance(review['required'], list) or not review['required'] or not all(review['required']):
            raise ValueError('Positive native text assertions required')
        _has(contents[key], review['required'])
        if key != release or 'reviewed_sha256' in review:
            if digest(contents[key].encode()) != review.get('reviewed_sha256'):
                raise ValueError('Reviewed employer content changed: ' + key)
    _has(contents[event], [policy['authorization']['beneficiary'], policy['authorization']['employer_act_citation']])
    return contents


def _notices(policy, records, pages, contents):
    follow_up = policy.get('follow_up')
    if follow_up is None:
        return []
    index = follow_up['index']
    specs = follow_up['notices']
    if (follow_up['banca_review'] != 'no_external_banca_designation_in_reviewed_sources'
            or index not in contents or not policy['html_reviews'][index].get('reviewed_sha256')
            or not isinstance(specs, list) or not 1 <= len(specs) <= 8):
        raise ValueError('A reviewed dated-notice index is required')
    from rebuild.institutions.directory_html import Tree, one
    tree = Tree(records[index]['raw'].decode('utf-8'))
    section = one(n for n in tree.root.nodes() if n.attrs.get('id') == policy['html_reviews'][index]['region'])
    if not section.valid:
        raise ValueError('Incomplete employer notice index')
    links = {urljoin(records[index]['url'], a.attrs['href']) for a in section.nodes('a') if a.valid and a.text()}
    result = []
    for spec in specs:
        key = spec['source']
        if (key == index or key not in contents or records[key]['url'] not in links
                or not policy['html_reviews'][key].get('reviewed_sha256')
                or not isinstance(spec['statement'], str) or not 12 <= len(spec['statement']) <= 600):
            raise ValueError('A dated notice requires reviewed source content and a native statement')
        _has(contents[key], [spec['statement']])
        dates = re.findall(r'publicado em (\d{2}/\d{2}/\d{4})\b', _region(pages[key], 'content'))
        if len(dates) != 1:
            raise ValueError('Employer notice publication date is ambiguous')
        published = datetime.strptime(dates[0], '%d/%m/%Y').date().isoformat()
        if published < policy['authorization']['publication_date']:
            raise ValueError('Notice predates this authorization')
        result.append({'source': key, 'publication_date': published, 'statement': spec['statement']})
    return result


def assess(policy, captures, failures, attempt):
    """Require the entire scoped act and fresh discovery proof for a qualified observation."""
    if failures is not None and (not isinstance(failures, list) or len(failures) > 16 or any(
            not isinstance(f, dict) or f.get('source') not in policy['documents'] or not isinstance(f.get('reason'), str)
            or len(f['reason']) > 240 for f in failures)):
        raise ValueError('Expected bounded source failure receipts')
    if not isinstance(attempt, dict) or set(attempt) != {'started_at', 'finished_at'}:
        raise ValueError('Timestamped authorization capture attempt required')
    started, finished = (datetime.fromisoformat(attempt[k]) for k in ('started_at', 'finished_at'))
    if (any(t.utcoffset() != timedelta(0) for t in (started, finished)) or started > finished
            or finished > datetime.now(timezone.utc) + timedelta(seconds=30)):
        raise ValueError('Ordered, nonfuture UTC attempt required')
    records, pages, gaps = replay(policy, captures)
    gaps.extend(f for f in (failures or []) if f not in gaps)
    observations = {key: {k: v for k, v in r.items() if k != 'raw'} for key, r in records.items()}
    stamps = sorted(datetime.fromisoformat(r['retrieved_at']) for r in observations.values())
    if finished - started > timedelta(seconds=SECONDS) or (stamps and not started <= stamps[0] <= stamps[-1] <= finished):
        gaps.append({'source': 'qualification', 'reason': 'Sources span more than one capture budget'})
    result = {'qualification_kind': KIND, 'route_key': policy['route_key'], 'state': 'unresolved', 'gaps': gaps,
              'active_admission': False, 'continuous_range': None, 'issuer': policy['authorization']['issuer'],
              'first_retrieved_at': stamps[0].isoformat() if stamps else None,
              'last_retrieved_at': stamps[-1].isoformat() if stamps else None,
              'attempt': attempt,
              'observations': observations, 'authorization': None}
    if gaps:
        return result
    try:
        facts = _qualify(policy, records, pages)
    except (ValueError, TypeError, KeyError, AttributeError, PyPdfError) as error:
        gaps.append({'source': 'qualification', 'reason': str(error)[:240]})
    else:
        result.update(state='qualified', authorization=facts)
    return result
