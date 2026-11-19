"""Resolve collective opening citations against exact MGI indexes and DOU originals."""
import re

from rebuild.blind.handoff_html import normalized
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.listings.authorization_leads import authorization_clause
from rebuild.listings.daily_dou_article import MAX_ARTICLE, _Article
from rebuild.listings.range_authority_index import _candidates, _child, _original
from rebuild.listings.range_dou import HTML_ACCEPT
from rebuild.listings.range_dou_authorizations import _employer, _signed_heading
from rebuild.listings.range_http import SourceFailure

_UNITS = re.compile(r'^([IVXLCDM]+)\s*[-–]\s*([^:\n]{3,160}):\s*[^\n;]+\bcargos?\b', re.M | re.I)
_RESPONSIBLE = re.compile(r'\bsob responsabilidade d[oa] ([^,.;]{3,160})[,.;]', re.I)


def employer_scope(text):
    """Return printed employer names or the responsible body of a shared register."""
    _, clause = authorization_clause(text)
    if 'distribuidos nos quadros de pessoal dos seguintes orgaos' in normalized(clause):
        article = re.split(r'(?im)^art\.\s*2º?', text, maxsplit=1)[0]
        units = _UNITS.findall(article)
        printed = re.findall(r'(?m)^([IVXLCDM]+)\s*[-–]', article)
        if not 2 <= len(units) <= 32 or printed != [key for key, _ in units] or len(set(printed)) != len(units):
            raise SourceFailure('collective_authorization_organs_unverified')
        return 'multiple', [name.strip() for _,name in units]
    try:
        return 'employer', [_employer(clause)['name']]
    except ValueError:
        responsible = _RESPONSIBLE.findall(clause)
        if len(responsible) == 1 and 'formacao de cadastro de reserva' in normalized(clause):
            return 'responsible', responsible
        raise


def _original_member(fetch, parent, candidate, cited, opening_day):
    url, title, kind, _ = candidate
    response = fetch(url,parent=parent,limit=MAX_ARTICLE,headers={'Accept':HTML_ACCEPT})
    if response.status != 200 or response.url != url:
        raise SourceFailure('collective_authorization_original_unavailable')
    official = _original(response,title,kind)
    if _signed_heading({'title':title,'issuer':official['issuer']}) != cited or official['date'] > opening_day:
        raise SourceFailure('collective_authorization_original_identity_mismatch')
    _, text, _ = _Article(response.raw).read()
    scope, names = employer_scope(text)
    return {'authorization':cited,'scope':scope,'organs':names,'status':'incorporated_in_opening',
            'url':url,'published_on':official['date'],'document_digest':official['document_digest']}


def _find_year(fetch, root, year, citations, opening_day, results, gaps):
    annual = fetch(_child(root,year),parent=root.url)
    index = fetch(_child(annual,'Portarias'),parent=annual.url)
    indexed, _ = _candidates(index)
    for cited in citations:
        matches = {}
        for variants in indexed.values():
            for item in sorted(variants):
                try:
                    printed = _signed_heading({'title':item[1], 'issuer':
                        'Ministério da Gestão e da Inovação em Serviços Públicos/Gabinete da Ministra'})
                except ValueError:
                    continue
                if printed == cited and item[2] == 'conduct':
                    matches[item[0]] = item
        try:
            if len(matches) != 1:
                raise SourceFailure('collective_authorization_index_match_unverified')
            results.append(_original_member(fetch,index.url,next(iter(matches.values())),cited,opening_day))
        except (OSError,ValueError) as error:
            gaps.append({'reason':str(error)[:240],'url':index.url,'authorization':cited})


def resolve(fetch, root_url, parent, opening):
    """Follow only the years and complete signed identities cited by the opening."""
    citations = opening['facts']['collective_authorizations']
    results,gaps = [],[]
    root = fetch(root_url,parent=parent)
    for year in sorted({ref['signed_on'][:4] for ref in citations}):
        selected = [ref for ref in citations if ref['signed_on'].startswith(year)]
        try:
            _find_year(fetch,root,year,selected,opening['published_on'],results,gaps)
        except (ValueError,OSError) as error:
            gaps.append({'reason':str(error)[:240],'url':root_url,'year':year})
    return sorted(results,key=lambda item:act_key(item['authorization'])),gaps
