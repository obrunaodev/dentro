"""Verify and publish a bounded first-party opening discovered by the banca scout."""

from datetime import datetime
from html import unescape
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.catalog.act_delivery import publish_act
from rebuild.events.act_snapshots import _lock
from rebuild.institutions.source import canonical, digest
from rebuild.listings.scout_gazette_opening import qualify
from rebuild.listings.scout_organizer import _host
from rebuild.listings.source_url_registry import record_banca_binding


_HEADER = re.compile(r'[^<>]{2,60}? - ([0-9]{6,15}) - Edital de Concurso Público\b', re.I)
_OPENING = re.compile(r'\bedital(?: de abertura de inscricoes)?\s+n[º°.o]*\s*'
                      r'(\d{1,6}/\d{4})(?:\s*[-–—]\s*abertura de inscricoes)?\b')
_ORGANIZER = re.compile(r'(?:sob a responsabilidade d[ao]|sera executado pel[ao]) '
                        r'([^.;]{4,130})[,.;]', re.I)
_REGISTRATION = re.compile(r'inscricoes (?:poderao ser realizadas|serao realizadas|estarao abertas) '
                           r'(?:no periodo )?de (\d{2}/\d{2}/\d{4}) a (\d{2}/\d{2}/\d{4})')


def _date(stamp):
    return datetime.strptime(stamp, '%d/%m/%Y').date()


def _article(raw, day):
    if not raw.lstrip().startswith(b'<') or not 0 < len(raw) <= 3 * 1024 * 1024:
        raise ValueError('Original publication format is not qualified for automatic intake')
    html = re.sub(rb'<(script|style)\b[^>]*>.*?</\1>', b' ', raw, flags=re.I | re.S)
    text = ' '.join(unescape(re.sub(rb'<[^>]*>', b' ', html).decode('latin1')).split())
    header = _HEADER.match(text)
    stamp = re.search(r'Publicação:\s*(\d{2}/\d{2}/\d{4})\s+([^a-z]{8,120}?)(?=\s+[A-Z][a-z])', text[:700])
    if header is None or stamp is None or f'Documento: {header[1]}' not in text[:500]:
        raise ValueError('Original publication and issuer are not verified')
    front, footer = normalized(text[:6000]), normalized(text[-6000:])
    opening = _OPENING.search(front)
    if (opening is None or 'abertura de inscricoes' not in front
            or 'concurso publico' not in front or 'processo seletivo simplificado' in front
            or re.search(r'\b(?:retificacao|homologacao|resultado final)\b', front[:opening.start()])):
        raise ValueError('Publication does not establish an original opening')
    signed = re.findall(r'\bem (\d{2}/\d{2}/\d{4}), as \d{1,2}:\d{2}', footer)
    published = _date(stamp[1])
    registration = set(_REGISTRATION.findall(normalized(text[:40000])))
    organizer = _ORGANIZER.search(text[:6000])
    if (len(signed) != 1 or _date(signed[0]) > published or published > day
            or not re.search(r'codigo verificador '+header[1]+r' e o codigo crc [a-f0-9]{8}\b', footer)
            or organizer is None or len(registration) != 1):
        raise ValueError('Signature, organizer or current schedule needs independent verification')
    start, end = map(_date, registration.pop())
    # A historic advert alone cannot establish whether the contest is still active.
    if not published <= day < start <= end or (start - published).days > 90:
        raise ValueError('Opening status requires an independent official recheck')
    return header[1], stamp[2].strip(), published, _date(signed[0]), organizer[1].strip()


def admit(db, scope, day, reference, referral, raw, checksum, *, work):
    """Admit only a fresh, complete original from a registered official publisher."""
    source_url = referral['edital_url']
    level, power, uf, city = scope.split(':')
    host = urlsplit(source_url).hostname
    if (level not in ('state', 'municipal') or not referral['official_chain']
            or referral['official_chain'][0]['url'] != reference
            or not host or not host.endswith('.gov.br')):
        return {'status': 'held', 'reason': 'opening_authority_unverified'}
    try:
        if raw.startswith(b'%PDF-') and len(referral['official_chain']) >= 2:
            identifier, issuer, published, signed, name = qualify(raw, day, referral, work)
        else:
            number, issuer, published, signed, name = _article(raw, day)
            identifier = 'SEI ' + number
    except (OSError, ValueError, OverflowError) as error:
        return {'status': 'held', 'reason': str(error)}
    territory = dict(level=level, power=power, jurisdiction_uf=uf,
                     jurisdiction_city=None if city == '-' else city)
    org = 'institution:' + digest(canonical([territory, normalized(issuer)]))
    identity = dict(issuer_id=org, kind='edital', identifier=identifier, signed_on=signed.isoformat())
    evidence = dict(identity=identity, references=[], beneficiary=dict(institution_id=org, name=issuer, **territory),
                    lifecycle='edital_published', published_on=published.isoformat(),
                    source=dict(url=source_url, document_digest=checksum,
                                proof_id=digest(canonical([scope, referral['official_chain'], checksum]))),
                    facts={'it_status': 'unresolved'})
    with db.transaction():
        _lock(db, 'scout-opening:' + scope)
        publishers = db.execute("""SELECT DISTINCT url FROM dentro_iaia_official_source_history
            WHERE scope=%s AND kind IN ('diario','orgao')""", (scope,)).fetchall()
        urls = {url for url, in publishers}
        if reference not in urls or not any(_host(url) == _host(source_url) for url in urls):
            return {'status': 'held', 'reason': 'opening_publisher_not_registered'}
        # A concurrent admission or a known candidate under another locator needs reconciliation.
        known = db.execute("""SELECT 1 FROM dentro_iaia_official_act_snapshot s
            CROSS JOIN LATERAL jsonb_array_elements(s.snapshot->'acts') a
            WHERE a#>>'{source,url}'=%s OR a#>>'{source,document_digest}'=%s
               OR (lower(s.snapshot#>>'{beneficiary,name}')=lower(%s)
                   AND a->>'lifecycle' IN ('authorized','preparatory','edital_published'))
            LIMIT 1""", (source_url, checksum, issuer)).fetchone()
        if known:
            return {'status': 'held', 'reason': 'opening_identity_needs_reconciliation'}
        opening = publish_act(db, evidence)
        if opening['status'] != 'queued':
            raise ValueError('Unexpected opening publication outcome')
        organizer = {**evidence, 'identity': {**identity, 'kind': 'clausula_de_banca'},
                     'references': [identity], 'lifecycle': 'banca_selected',
                     'facts': {'organizer': {'name': name, 'stage': 'organizer_selected'}}}
        bound = publish_act(db, organizer)
        if bound['contest_id'] != opening['contest_id'] or bound['status'] != 'queued':
            raise ValueError('Organizer clause did not bind to its admitted opening')
        record_banca_binding(db, scope, day, opening['contest_id'], checksum, referral)
    return opening
