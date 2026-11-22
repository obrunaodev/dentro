"""Read explicit concurso authorizations inside a verified gazette edition."""
import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.institutions.source import canonical, digest


_HEADER = re.compile(r'(?im)^\s*PORTARIA\s+N[º°.]\s*(\d+),\s*(DE [^\n]+)\s*$')
_BOUNDARY = re.compile(r'(?im)^\s*(?:portaria|edital|decreto|ordem de serviço)\s+n[º°.]')
_AUTHORIZES = re.compile(r'(?i)\bArt\.\s*1[º°.]\s+Autorizar a realização de concurso público\s+'
                         r'para o provimento de (?:cargos|empregos) públicos\s+'
                         r'(?:do|no) quadro (?:permanente|de pessoal)\s+'
                         r'd[aoe] (.{5,150}?)(?=\s*\(|,|\.)')
_ISSUER = re.compile(r'(?i)^\s*[AO] SECRET[ÁA]RI[OA] DE ESTADO (.{5,140}?),\s*no uso\b')


def _columns(text):
    lines = text.splitlines()
    if not lines:
        return []
    width = max(map(len,lines))
    center = width//2
    # Ambiguous lines that cross the gutter break the local proof instead of joining two acts.
    left, right = [], []
    for line in lines[1:]:
        runs = list(re.finditer(r'\S+(?: {1,5}\S+)*',line))
        if any(run.start()<center<run.end() for run in runs):
            left.append('\x00')
            right.append('\x00')
        else:
            left.append(' '.join(run.group() for run in runs if run.end()<=center))
            right.append(' '.join(run.group() for run in runs if run.start()>=center))
    return ['\n'.join(left),'\n'.join(right)]


def _evidence(heading, body, proof, page, territory):
    if '\x00' in body:
        body = body.partition('\x00')[0]
    issuer = _ISSUER.match(body)
    preamble, separator, operative = re.split(r'(\bresolve\s*:)',body,maxsplit=1,flags=re.I) if re.search(
        r'\bresolve\s*:',body,re.I) else (body,'','')
    passage = _AUTHORIZES.match(' '.join(operative.split()))
    if not issuer or not separator or not passage or len(preamble) > 1400:
        return None
    stamps = dates(heading[2])
    if len(stamps) != 1:
        return None
    stamp, = stamps
    if stamp > proof['date']:
        return None
    issuer_name = 'Secretaria de Estado ' + ' '.join(issuer[1].split())
    employer = passage[1].strip()
    ids = ['institution:'+digest(canonical([territory,normalized(name)])) for name in (issuer_name,employer)]
    identity = dict(issuer_id=ids[0],kind='portaria',identifier=f'{int(heading[1])}/{stamp[:4]}',signed_on=stamp)
    source = dict(url=proof['edition_url'],document_digest=proof['edition_sha256'],
                  proof_id=digest(canonical([proof,page,heading[0],passage[0]])))
    return dict(identity=identity,references=[],beneficiary=dict(institution_id=ids[1],name=employer,**territory),
                lifecycle='authorized',published_on=proof['date'],source=source,facts={'it_status':'unresolved'})


def collect(proof, pages, territory):
    """Return only authorizations with a dated heading and explicit beneficiary in one column."""
    for page,text in enumerate(pages,1):
        for column in _columns(text):
            for heading in _HEADER.finditer(column):
                boundary = _BOUNDARY.search(column,heading.end())
                tail = boundary.start() if boundary else len(column)
                if record := _evidence(heading,column[heading.end():tail],proof,page,territory):
                    yield record
