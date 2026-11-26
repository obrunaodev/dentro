"""Verify a city-issued opening from its printed heading through its first signed conclusion."""
import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.events.act_snapshots_evidence import validate_evidence
from rebuild.institutions.source import canonical, digest
from rebuild.inventory.municipal_portals import issuer_in_title
from rebuild.listings.national_source_leads import municipal_identity, municipal_uf
from rebuild.listings.reader_municipal_opening import _DATE, _PERMANENT, _TEMPORARY
from rebuild.listings.reader_statutory_opening import _FIXED_TERM

_TITLE = re.compile(r'edital de abertura(?: (?:das?|de) inscricoes)?')
_NUMBER = re.compile(r'concurso publico (?:n[.º°o]*\s*)?(\d{1,5})\s*/\s*(20\d{2})')
_NEXT = re.compile(r'^(?:anexo (?:[ivxlcdm]+|\d+)\s*[-–—:]|edital (?:de abertura|n[.º°o]*\s*\d)|'
                   r'retificacao\b|publicacao de resultado\b|concurso publico n[.º°o]*\s*\d)')
_OTHER_ACT = re.compile(r'^(?:decreto|portaria|resolucao|lei)\b')
_AMENDS = re.compile(r'\b(?:retifica(?:cao|r|m)?|aditamento|republicacao|homologacao do resultado|processo seletivo simplificado)\b')
_REGIME = re.compile(r'\bregime juridico (?:sera|e) (?:o )?(?:celetista|estatutario)\b')
_DECLARE = re.compile(r'(?:faz saber que (?:estarao|estao) abertas as inscricoes para (?:o )?'
                      r'|torna public[ao] (?:a realizacao (?:de|do)|a abertura (?:de|do)) )concurso publico\b')


def _headings(lines):
    matches = [(index, m) for index, line in enumerate(lines[:-1]) if _TITLE.fullmatch(line)
               and (m := _NUMBER.fullmatch(lines[index+1]))]
    return matches[0] if len(matches) == 1 and int(matches[0][1][1]) else None


def has_heading(lines):
    """Screen a page for an opening title immediately followed by its printed concurso number."""
    return _headings(lines) is not None


def _issuer_line(line, issuer):
    # Portal titles can include a branding suffix. For an act require a standalone issuer heading.
    return (len(line) <= 160 and not re.search(r'[,;:.|–—]',line)
            and line.startswith('prefeitura ') and issuer_in_title(issuer,line))


def _declaration(lines, at, issuer):
    labels = {line for line in lines[:at] if _issuer_line(line,issuer)}
    body = ' '.join(lines[at+2:at+9])
    if len(labels) != 1 or _AMENDS.search(' '.join(lines[:at+3])):
        raise ValueError('Municipal opening has a conflicting issuer or amendment heading')
    label = labels.pop()
    if not re.match(r'(?:a )?' + re.escape(label) + ' ' + _DECLARE.pattern,body) or not re.search(
            r'\bpara (?:o )?provimento (?:d[eo]s?|dos) cargos?\b',body[:950]):
        raise ValueError('Municipal opening has no operative declaration by the named employer')
    return label


def _signing(lines, city, sigla, issuer):
    for i,line in enumerate(lines):
        match = re.fullmatch(re.escape(city) + r'(?:\s*[-/(]\s*([a-z]{2})\)?)?,\s*(' + _DATE + r')\.?',line)
        if not match:
            continue
        for j in range(i+2,min(i+12,len(lines)-1)):
            if (re.fullmatch(r'prefeit[oa](?: municipal)?',lines[j])
                    and re.fullmatch(r'[a-z]+(?: [a-z]+){1,9}',lines[j-1])
                    and _issuer_line(lines[j+1],issuer)):
                if match[1] and match[1].upper() != sigla:
                    raise ValueError('Printed signing UF differs from the verified municipality')
                return i, next(iter(dates(match[2])))
    return len(lines), None


def qualify(scope, pages, start, published, url, pdf_sha):
    """Accept the opening only when the same contiguous issuer act supplies regime and signature."""
    issuer, sigla = municipal_identity(scope), municipal_uf(scope)
    if not issuer or not scope.startswith('municipal:executive:') or not 0 <= start < len(pages):
        raise ValueError('Expected a verified Executive city and an original page')
    city = normalized(issuer).removeprefix('prefeitura municipal de ')
    regime = False
    for pos in range(start,min(start+96,len(pages))):
        raw_lines = [line.strip() for line in pages[pos].splitlines() if line.strip()]
        lines = [normalized(line) for line in raw_lines]
        if pos == start:
            if not (heading := _headings(lines)):
                raise ValueError('Page has no unique numbered municipal opening heading')
            at, number = heading
            label = _declaration(lines, at, issuer)
            lines = lines[at+2:]
            raw_lines = raw_lines[at+2:]
        elif label not in lines[:10]:
            raise ValueError('Contiguous municipal act lost its printed employer heading')
        end, signed = _signing(lines,city,sigla,issuer)
        if any(_NEXT.match(line) or (raw.isupper() and _OTHER_ACT.match(line))
               for raw,line in zip(raw_lines[:end],lines[:end])):
            raise ValueError('A different act or annex begins before the opening signature')
        for line,raw_line in zip(lines[:end],raw_lines[:end]):
            if raw_line.isupper() and len(line) < 120 and not _issuer_line(line,issuer) and (
                    re.fullmatch(r'(?:prefeitura|camara)(?: municipal)? d[aeo] [a-z ]+',line)):
                raise ValueError('An intervening page identifies a different municipal authority')
        body = ' '.join(lines[:end])
        if _TEMPORARY.search(body) or _FIXED_TERM.search(body):
            raise ValueError('Time-limited selection conflicts with permanent municipal employment')
        regime |= bool(_REGIME.search(body) or _PERMANENT.search(body))
        if signed:
            if signed > published.isoformat() or signed[:4] != number[2] or not regime:
                raise ValueError('Municipal opening lacks a consistent date or permanent employment evidence')
            break
    else:
        raise ValueError('Municipal opening lacks a printed same-authority signed conclusion')
    level,branch,uf,code = scope.split(':')
    institution = 'institution:' + digest(canonical(['municipal-direct-authority',level,branch,uf,code]))
    act = dict(identity=dict(kind='edital',issuer_id=institution,identifier=f'{int(number[1])}/{number[2]}',signed_on=signed),
               references=[],beneficiary=dict(name=issuer,level=level,power=branch,jurisdiction_uf=uf,
                                               jurisdiction_city=code,institution_id=institution),
               lifecycle='edital_published',published_on=published.isoformat(),facts={'it_status':'unresolved'},
               source=dict(url=url,document_digest=pdf_sha,proof_id=digest(canonical([scope,pdf_sha,start+1,pos+1,signed]))))
    validate_evidence(act)
    return act
