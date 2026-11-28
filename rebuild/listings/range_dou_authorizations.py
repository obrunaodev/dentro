"""Bind listed DOU authorization leads to named employers in their operative text."""

from datetime import date
import re
import time
from functools import partial
from urllib.parse import parse_qs, urlsplit

from rebuild.core.text import dates, normalized
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.core.encoding import canonical, digest
from rebuild.listings.authorization_leads import authorization_clause, authorization_leads
from rebuild.listings.daily_dou_article import MAX_ARTICLE, article_url, read_article_evidence
from rebuild.listings.range_dou import HTML_ACCEPT, SECTION_BYTES, _Page, _read_section, _reader
from rebuild.listings.range_handoff import _body
from rebuild.transport.http import Response
from rebuild.transport.bodies import retain


_HEADING = re.compile(r'(portaria|resolucao|ato|decreto|deliberacao|decisao)(?:[ /][a-z0-9/-]+){0,5} '
                      r'n[º°o.]\s*([0-9.]+(?:/[0-9]{4})?), de (\d{1,2} de [a-z]+ de \d{4})')
_EMPLOYER = re.compile(
    r'\b(?:quadro(?: de pessoal| permanente(?: de pessoal)?)|cargos(?: efetivos)?|vagas) '
    r'(?:do|da|dos|das) (?P<name>[^;,.:]{3,160}?)(?=[,.;:]| (?:para|conforme|nos termos|em conformidade|'
    r'observad[oa]s?|destinad[oa]s?)\b|$)', re.I,
)
_ACRONYM = re.compile(r'(?P<name>[^()]+) \((?P<acronym>[A-Z][A-Za-z]{1,11})\)')
_ANNEX_REF = re.compile(r'\b(?:no|nos) anexos?(?: [ivxlcdm]+)? desta (?:portaria|resolucao|decreto|decisao|deliberacao)\b')
_PLURAL_DISTRIBUTION = re.compile(r'\bdistribuid[oa]s (?:nos quadros de pessoal dos|entre os|entre as) '
                                  r'(?:seguintes )?(?:orgaos|entidades)\b')
_UNALLOCATED = 'multi_beneficiary_authorization'


def _identity(namespace, value):
    return 'institution:' + digest(canonical([namespace, normalized(value)]))


def _signed_heading(publication):
    heading = _HEADING.fullmatch(re.sub(r'\s*\(\*{1,3}\)$', '', normalized(publication['title'])))
    if heading is None:
        raise ValueError('Unsupported numbered and signed DOU authorization heading')
    kind, number, stamp = heading.groups()
    found = dates(stamp)
    if len(found) != 1:
        raise ValueError('Official DOU heading lacks one unambiguous signed date')
    serial, sep, year = number.partition('/')
    if not re.fullmatch(r'(?:[0-9]{1,8}|[0-9]{1,3}(?:\.[0-9]{3}){1,2})', serial):
        raise ValueError('Unsupported official DOU authorization serial')
    identifier = str(int(serial.replace('.', '')))
    if identifier == '0':
        raise ValueError('Unsupported zero official act serial')
    return {'issuer_id': _identity('dou-issuer-v1', publication['issuer']), 'kind': kind,
            'identifier': identifier + sep + year, 'signed_on': found.pop()}


def _employer_name(name):
    suffix = _ACRONYM.fullmatch(name)
    if suffix is None:
        return name
    acronym = suffix['acronym'].lower()
    # Initials and word prefixes cover printed acronyms such as legislative and foundation names.
    prefixes = {''}
    for word in re.findall(r'[a-z]+', normalized(suffix['name'])):
        prefixes |= {prefix + word[:length] for prefix in prefixes
                     for length in range(1, min(len(word), len(acronym) - len(prefix)) + 1)
                     if acronym.startswith(prefix + word[:length])}
    if acronym not in prefixes:
        raise ValueError('The DOU employer parenthetical does not abbreviate its printed name')
    return suffix['name'] + ' - ' + suffix['acronym']


def _employer(clause):
    matches = set()
    for match in _EMPLOYER.finditer(clause):
        # A repeated governing article can introduce another beneficiary, even after a comma.
        if (re.search(r'\be\s+d[oa]s?\b', match['name'], re.I)
                or re.match(r'\s*,\s*e\s+d[oa]s?\b', clause[match.end():], re.I)):
            raise ValueError('The DOU operative article has ambiguous coordinated employers')
        matches.add(_employer_name(match['name'].strip()))
    if len(matches) != 1:
        raise ValueError('The DOU operative article does not name one employer in a supported clause')
    name = matches.pop()
    if not name[0].isupper() or not all(char.isalpha() or char in " -’'" for char in name):
        raise ValueError('The DOU operative article lacks a bounded explicit employer name')
    return {'institution_id': _identity('dou-beneficiary-v1', name), 'name': name,
            'level': None, 'power': None, 'jurisdiction_uf': None, 'jurisdiction_city': None}


def _article_facts(raw, text, section):
    from rebuild.events.gazette_correction import prior_locator
    from rebuild.listings.authorization_allocations import authorized_roles

    facts = {'official_section':section}
    prior = prior_locator(text)
    if prior:
        facts['corrects_dou_locator'] = prior
    allocation = authorized_roles(raw)
    if allocation:
        facts['authorized_roles'] = allocation
    return facts


def _qualified(publication, day, receipt, listing_digest, kind, version=2):
    article = read_article_evidence(publication, day, receipt)
    text = article['text']
    # Publisher banners can change on every GET. Keep raw HTTP bytes in proof and use
    # the exact article-owned words as the document address across repeat checks.
    document = ' '.join(text.split()).encode()
    document_digest = digest(document)
    if normalized(text.splitlines()[0]) != normalized(publication['title']):
        raise ValueError('The DOU body lacks the exact standalone act heading')
    operative = authorization_clause(text)
    if operative is None or operative[0] != kind:
        raise ValueError('The DOU original Article 1 does not confirm the listed authorization')
    if version not in (1, 2):
        raise ValueError('Unsupported authorization proof version')
    proof = {'version': version, 'publication_id': publication['publication_id'],
             'listing_url': publication['listing_url'], 'listing_digest': listing_digest,
             'article_url': publication['url'], 'article_digest': receipt['sha256'], 'document_digest': document_digest,
             'section': publication['section'], 'locator': publication['locator'],
             'certified_url': article['certified_url'], 'operation': operative[0]}
    proof_id = digest(canonical(proof))
    evidence = {'identity': _signed_heading(publication),
                'published_on': day.isoformat(),
                'source': {'url': receipt['url'], 'document_digest': document_digest, 'proof_id': proof_id},
                'facts': {'official_heading': publication['title'], 'official_issuer': publication['issuer'],
                          'official_clause': operative[1], 'official_locator': publication['locator']}}
    instruction = normalized(operative[1]).partition(':')[0]
    if version == 2 and kind == 'conduct' and _PLURAL_DISTRIBUTION.search(instruction):
        if not _ANNEX_REF.search(instruction) or not any(
                re.fullmatch(r'anexo(?: [ivxlcdm]+)?', normalized(line)) for line in text.splitlines()):
            raise ValueError('The multi-beneficiary DOU authorization lacks its cited annex')
        evidence.update(type=_UNALLOCATED, reason='allocation_across_beneficiaries_in_annex',
                        proof={'proof_id': proof_id, **proof})
        return evidence, evidence['proof'], document
    evidence.update(references=[], beneficiary=_employer(operative[1]),
                    lifecycle='authorized' if kind == 'conduct' else 'preparatory')
    if version == 2:
        evidence['facts'].update(_article_facts(receipt['raw'],text,publication['section']))
    validate_evidence(evidence)
    return evidence, {'proof_id': proof_id, **proof}, document


def _request(rows, url, *, parent=None):
    matches = [r for r in rows if r['url'] == url and r['method'] == 'GET' and r['status'] == 200
               and r.get('sha256') and (parent is None or r['parent'] == parent)]
    if len({r['sha256'] for r in matches}) != 1:
        raise ValueError('The DOU response does not have one exact retained source body')
    return matches[-1]


def _receipt(url, row, raw, content_type):
    return {'requested_url': url, 'url': row['url'], 'hops': [{'url': url, 'status': 200}],
            'content_type': content_type, 'retrieved_at': row['retrieved_at'], 'sha256': row['sha256'], 'raw': raw}


def _historic_history(fetch, evidence, profiles, *, allow_generic, deadline):
    protocol = profiles.get(evidence['beneficiary']['institution_id'])
    if evidence['lifecycle'] != 'authorized':
        return
    roles = [row['title'] for row in evidence['facts'].get('authorized_roles', ())]
    if not roles:
        return
    if protocol is None and allow_generic:
        from rebuild.listings.range_prior_edital import PROTOCOL, classify_prior_history

        rows = classify_prior_history(partial(fetch, timeout=4), evidence, roles, deadline)
        if rows:
            evidence['facts'].update(history_it=rows, history_adapter=PROTOCOL)
    elif protocol is None:
        return
    elif protocol == 'bcb-chronological':
        from rebuild.listings.range_bcb_history import classify_bcb_history

        rows = classify_bcb_history(fetch, evidence, roles, deadline)
        if rows:
            evidence['facts']['history_it'] = rows
    elif protocol == 'rfb-staff-archive':
        from rebuild.listings.range_rfb_history import classify_rfb_history

        finding = classify_rfb_history(fetch, evidence, roles, deadline)
        if finding is not None:
            evidence['facts']['history_assessment'] = finding
    else:
        raise ValueError('Historical role archive protocol is unqualified')
    validate_evidence(evidence)


def capture_authorizations(result, day, fetch, *, history_profiles=None):
    """Retain original article proofs for every undisputed authorization screening lead."""
    disputed = {gap['publication_id'] for gap in result['gaps'] if 'publication_id' in gap}
    result.update(authorization_leads=[], official_acts=[], official_act_proofs=[], unallocated_authorizations=[])
    for candidate in authorization_leads(result['publications']):
        publication, kind = candidate['publication'], candidate['kind']
        identity = publication['publication_id']
        if identity in disputed:
            continue
        result['authorization_leads'].append({'publication_id': identity, 'kind': kind})
        try:
            url, parent = article_url(publication), publication['listing_url']
            listing = _request(fetch.receipts, parent)
            response = fetch(url, parent=parent, limit=MAX_ARTICLE, headers={'Accept': HTML_ACCEPT})
            if response.url != url or response.status != 200:
                raise ValueError('The DOU original article did not return a direct successful response')
            row = _request(fetch.receipts, url, parent=parent)
            medium = response.headers.get('content-type', '').partition(';')[0].strip().lower()
            evidence, proof, document = _qualified(publication, day, _receipt(url, row, response.raw, medium),
                                                   listing['sha256'], kind)
            retain(fetch.directory, document)
        except (ValueError, OSError) as error:
            result['gaps'].append({'publication_id': identity, 'url': publication['url'], 'stage': 'original_article',
                                   'reason': str(error)[:240], 'status': 'incomplete'})
            continue
        if evidence.get('type') == _UNALLOCATED:
            result['unallocated_authorizations'].append(evidence)
        else:
            result['official_acts'].append(evidence)
            result['official_act_proofs'].append(proof)

    if history_profiles is not None:
        _collect_historical_results(result, fetch, history_profiles)
    return result


def _collect_historical_results(result, fetch, profiles):
    # Optional history runs only after all operative authorizations have been retained.
    generic_budget = 3
    deadline = min(fetch.deadline, time.monotonic() + 15)
    for evidence in result['official_acts']:
        if time.monotonic() >= deadline:
            break
        try:
            generic = (generic_budget > 0 and evidence['lifecycle'] == 'authorized'
                       and bool(evidence['facts'].get('authorized_roles'))
                       and evidence['beneficiary']['institution_id'] not in profiles)
            if generic:
                generic_budget -= 1
            candidate = {**evidence, 'facts': dict(evidence['facts'])}
            _historic_history(fetch, candidate, profiles, allow_generic=generic, deadline=deadline)
            evidence['facts'] = candidate['facts']
        except (ValueError, OSError, KeyError, TypeError, TimeoutError) as error:
            result.setdefault('historical_coverage', []).append({
                'url': evidence['source']['url'], 'stage': 'historical_it',
                'reason': str(error)[:240], 'status': 'unresolved',
            })


def _replay_listing(result, day, proof, bodies):
    url = proof['listing_url']
    section, = parse_qs(urlsplit(url).query).get('secao', [])
    observed = _request(result['requests'], url)
    if observed['sha256'] != proof['listing_digest']:
        raise ValueError('The retained DOU listing receipt disagrees with the act proof')
    raw = _body(bodies, observed['sha256'], SECTION_BYTES)
    reader = _reader(_Page(raw), url, ())
    if reader is None:
        raise ValueError('The retained DOU listing no longer establishes its reader')

    def retrieved(request, **_options):
        if request != url:
            raise ValueError('DOU replay requested a different listing')
        return Response(url, raw, 200, {'content-type': 'text/html'})

    _, _, publications = _read_section(reader, day, section.upper(), url, None, retrieved)
    return next((row for row in publications if row['publication_id'] == proof['publication_id']), None)


def _replay_original(result, proof, bodies):
    if any(gap.get('publication_id') == proof['publication_id'] for gap in result['gaps']):
        raise ValueError('The retained DOU listing disputed this act')
    day = date.fromisoformat(result['day'])
    publication = _replay_listing(result, day, proof, bodies)
    candidates = list(authorization_leads([publication])) if publication is not None else []
    if len(candidates) != 1:
        raise ValueError('The retained listing does not include the disputed authorization lead')
    url = article_url(publication)
    row = _request(result['requests'], url, parent=publication['listing_url'])
    raw = _body(bodies, row['sha256'], MAX_ARTICLE)
    observed = _qualified(publication, day, _receipt(url, row, raw, 'text/html'),
                          proof['listing_digest'], candidates[0]['kind'], proof['version'])
    derived, observed_proof, document = observed
    if observed_proof != proof or _body(bodies, proof['document_digest'], MAX_ARTICLE) != document:
        raise ValueError('The retained original DOU authorization does not replay exactly')
    return derived


def replay_unallocated_authorization(result, evidence, bodies):
    """Verify an unallocated authorization against its exact retained original and listing."""
    if not isinstance(evidence, dict) or evidence.get('type') != _UNALLOCATED:
        raise ValueError('An unallocated DOU authorization is required for replay')
    proof_id = evidence['source']['proof_id']
    records = [row for row in result.get('unallocated_authorizations', ())
               if row['source']['proof_id'] == proof_id]
    if records != [evidence] or _replay_original(result, evidence['proof'], bodies.resolve()) != evidence:
        raise ValueError('The retained unallocated DOU authorization does not replay exactly')
    return evidence


def replay_authorization(result, evidence, bodies):
    """Rebuild an authorization using its retained listing and owned official article bytes."""
    bodies = bodies.resolve()
    proof_id = evidence['source']['proof_id']
    proofs = [row for row in result['official_act_proofs'] if row['proof_id'] == proof_id]
    if len(proofs) != 1:
        raise ValueError('The retained authorization lacks one matching proof')
    derived = _replay_original(result, proofs[0], bodies)
    roles = [item['title'] for item in derived['facts'].get('authorized_roles', ())]
    if 'history_it' in evidence['facts']:
        from rebuild.listings.range_bcb_history import replay_bcb_history
        from rebuild.listings.range_prior_edital import PROTOCOL, replay_prior_history

        adapter = evidence['facts'].get('history_adapter')
        if adapter == PROTOCOL:
            rows = replay_prior_history(result['requests'], bodies, derived, roles, time.monotonic() + 55)
            derived['facts'].update(history_it=rows, history_adapter=PROTOCOL)
        elif adapter is None:
            derived['facts']['history_it'] = replay_bcb_history(result['requests'], bodies, derived,
                                                                roles, time.monotonic() + 55)
        else:
            raise ValueError('Unqualified prior-role archive replay')
    if 'history_assessment' in evidence['facts']:
        from rebuild.listings.range_rfb_history import replay_rfb_history

        derived['facts']['history_assessment'] = replay_rfb_history(result['requests'], bodies, derived,
                                                                    roles, time.monotonic() + 55)
    validate_evidence(derived)
    if derived != evidence:
        raise ValueError('The retained original DOU authorization does not replay exactly')
    return evidence


def replay_catalog_authorization(result, evidence, bodies):
    """Enrich republication evidence only when its cited original also replays from retained bytes."""
    from rebuild.events.gazette_correction import supersedes

    bodies = bodies.resolve()
    act = replay_authorization(result, evidence, bodies)
    if 'official_section' not in act['facts']:
        # Verify old receipts with their original policy before deriving new facts from their exact article bytes.
        from rebuild.listings.daily_dou_article import _Article

        proof = next(p for p in result['official_act_proofs'] if p['proof_id'] == act['source']['proof_id'])
        raw = _body(bodies,proof['article_digest'],MAX_ARTICLE)
        _, text, _ = _Article(raw).read()
        act = {**act, 'facts':{**act['facts'],**_article_facts(raw,text,proof['section'])}}
        validate_evidence(act)
    if 'corrects_dou_locator' not in act['facts']:
        return act
    candidates = [other for other in result['official_acts'] if supersedes(act, other)]
    if len(candidates) != 1:
        return act
    original = replay_authorization(result, candidates[0], bodies)
    return {**act, 'facts': {**act['facts'], 'corrects_document_digest': original['source']['document_digest']}}
