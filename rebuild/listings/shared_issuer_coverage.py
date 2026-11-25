"""Attribute shared editions to the issuers proven on the original printed pages."""

from datetime import date, timedelta
import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings import amm_mg_issuer_coverage, jmg_municipal_coverage, source_amm_mg
from rebuild.listings.source_assomasul import ARCHIVE, ROOT


_HASH = re.compile('[a-f0-9]{64}')


def _documents(payload, day):
    requests = {(r.get('url'), r.get('parent'), r.get('sha256')) for r in payload.get('requests', ())
                if r.get('status') == 200 and r.get('method') == 'GET' and isinstance(r.get('sha256'), str) and _HASH.fullmatch(r['sha256'])}
    if not any(url == ROOT and parent is None for url, parent, _ in requests):
        return
    stamp, listing = day.isoformat(), ARCHIVE + '?data=' + day.strftime('%d/%m/%Y')
    coverage = {row.get('sha256') for row in payload.get('archive_coverage', ()) if row.get('date') == stamp}
    for doc in payload.get('original_documents', ()):
        if (doc.get('kind') == 'official_gazette' and doc.get('date') == stamp
                and doc.get('listing_sha256') in coverage and (listing, ROOT, doc['listing_sha256']) in requests
                and (doc.get('url'), listing, doc.get('document_sha256')) in requests):
            yield doc


def _issuer(scope, place, proof):
    level, power, _, _ = scope.split(':')
    try:
        issued = date.fromisoformat(proof['day'])
        origin = urlsplit(proof['original_url'])
    except (KeyError, TypeError, ValueError):
        return
    if (proof.get('listing_url') != ARCHIVE + '?data=' + issued.strftime('%d/%m/%Y')
            or origin.scheme != 'https' or not origin.netloc or not origin.path.lower().endswith('.pdf')
            or not re.fullmatch(r'[1-9][0-9]{0,7}[a-z]?(?:-supplement)?', str(proof.get('issue')))):
        return
    prefix = {'executive':'prefeitura municipal de ', 'legislative':'camara municipal de '}.get(power)
    # The reader verifies "Associação dos Municípios de Mato Grosso do Sul" on the cover.
    if (level == 'municipal' and place and place[1] == 'MS' and prefix and proof.get('branch') == power
            and proof.get('verification') == 'assomasul_dated_issuer_page' and proof.get('root') == ROOT
            and type(proof.get('issuer_page')) is int and proof['issuer_page'] > 1
            and all(isinstance(proof.get(k), str) and _HASH.fullmatch(proof[k])
                    for k in ('original_sha256', 'listing_sha256'))):
        expected = prefix + normalized(place[0])
        if proof.get('label') == expected:
            return expected


def attested_issuers(target, day, input_digest, receipt_digest, payload, proofs, locations):
    """Match a current checkpoint's printed issuer and page to independently registered authorities."""
    root, url, profile = (target[k] for k in ('root','url','profile'))
    if (url != ROOT or profile.get('protocol') != 'assomasul-gazette' or payload.get('state') != 'checked'
            or payload.get('gaps') != [] or payload.get('root') != root or payload.get('root_url') != url
            or payload.get('adapter') != profile['adapter'] or payload.get('day') != day.isoformat()
            or input_digest != digest(canonical([root,url,profile,day.isoformat()]))
            or receipt_digest != digest(canonical(payload))):
        return
    for doc in _documents(payload, day):
        for scope, evidence_sha, proof in proofs:
            label = _issuer(scope, locations.get(scope), proof)
            page = doc.get('issuer_pages', {}).get(label)
            if (type(page) is not int or page <= 1 or evidence_sha != digest(canonical(proof))
                    or urlsplit(proof['original_url']).netloc != urlsplit(doc['url']).netloc):
                continue
            if (proof.get('day') == day.isoformat() and proof.get('issue') == doc.get('number')
                    and (proof.get('original_url'), proof['original_sha256'], proof['issuer_page'])
                    != (doc['url'], doc['document_sha256'], page)):
                continue
            yield scope, doc['url'], doc['document_sha256'], page


def shared_observations(connection, as_of, locations):
    """Expose scoped observations only for a latest, enabled, successful shared-reader run."""
    readers = ((ROOT, 'assomasul_dated_issuer_page', 'assomasul-gazette', attested_issuers),
               (source_amm_mg.ROOT, source_amm_mg.PROOF, source_amm_mg.PROFILE['protocol'],
                amm_mg_issuer_coverage.attested_issuers),
               (jmg_municipal_coverage.ROOT, jmg_municipal_coverage.PROOF, jmg_municipal_coverage.PROTOCOL,
                jmg_municipal_coverage.attest))
    for url, verification, protocol, attest in readers:
        yield from _observations(connection, as_of.date(), locations, url, verification, protocol, attest)


def _observations(connection, day, locations, url, verification, protocol, attest):
    proofs = connection.execute("""WITH latest AS (
        SELECT DISTINCT ON (scope,route_key) scope,url,evidence_sha256,evidence,recorded_at,observed_on
        FROM public.dentro_iaia_official_source_history WHERE kind='diario'
        ORDER BY scope,route_key,observed_on DESC,recorded_at DESC,evidence_sha256 DESC
    ), current AS (SELECT DISTINCT ON (scope,url) * FROM latest
        ORDER BY scope,url,observed_on DESC,recorded_at DESC,evidence_sha256 DESC)
    SELECT scope,evidence_sha256,evidence FROM current WHERE url=%s AND observed_on<=%s
      AND evidence->>'verification'=%s""", (url, day, verification)).fetchall()
    if not proofs:
        return
    rows = connection.execute("""SELECT s.target,o.observation_day,o.result,
            c.publication_day,c.input_digest,c.receipt_digest,c.payload
        FROM public.dentro_iaia_source_recheck_schedule s JOIN LATERAL (
            SELECT observation_day,state,result,target FROM public.dentro_iaia_source_recheck_observation
            WHERE schedule_key=s.schedule_key ORDER BY observation_day DESC LIMIT 1
        ) o ON o.state='complete' AND o.target=s.target JOIN LATERAL (
            SELECT publication_day,input_digest,receipt_digest,payload FROM public.dentro_iaia_date_range_checkpoint
            WHERE run_id=o.result->>'run_id' AND root_id=s.target#>>'{root,id}'
              AND publication_day=o.observation_day-1 ORDER BY attempt DESC LIMIT 1
        ) c ON true WHERE s.enabled AND s.kind='range' AND s.target->>'url'=%s
            AND s.target#>>'{profile,protocol}'=%s
            AND o.result->>'root_id'=s.target#>>'{root,id}' AND o.observation_day BETWEEN %s AND %s""",
        (url, protocol, day-timedelta(days=1), day)).fetchall()
    for target, observed, result, pub_day, inputs, receipt, payload in rows:
        scopes = {scope for scope, _, _, _ in attest(
            target, pub_day, inputs, receipt, payload, proofs, locations)}
        for scope in sorted(scopes):
            yield scope, url, observed, 'complete', True, result
