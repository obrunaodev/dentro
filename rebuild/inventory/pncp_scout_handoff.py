"""Supply PNCP contract identities to the existing edital verifier without granting source trust."""
from datetime import date, timedelta
import re
from time import monotonic
from rebuild.blind.handoff_html import normalized
from rebuild.inventory.pncp_contract_batch import lead_handoff
from rebuild.listings.scope_policy import applicable
from rebuild.listings.source_discovery_worker import DirectoryLinks

LEVELS={'F':'federal','E':'state','M':'municipal','D':'state'}
POWERS={'E':'executive','L':'legislative','J':'judiciary'}
CNPJ=re.compile(r'\bcnpj(?:\s*n[ºo°.]*)?\s*[:\-–]?\s*([a-z0-9]{2}\.?[a-z0-9]{3}\.?[a-z0-9]{3}/?[a-z0-9]{4}-?\d{2})\b',re.I)


def scopes(db, lead):
    """Return possible registered scopes; branching ambiguity only permits investigation."""
    gov=LEVELS.get(lead['sphere'])
    if gov is None: return []
    powers=[POWERS[lead['power']]] if lead['power'] in POWERS else []
    if not powers and gov=='municipal' and lead['power']=='N':
        powers=['executive','legislative']
    uf=city='-'
    if gov!='federal':
        row=db.execute('''SELECT uf.ibge_code,g.ibge_code FROM public.dentro_iaia_geography uf
            JOIN public.dentro_iaia_geography g ON g.parent_id=uf.geography_id
            WHERE uf.level='uf' AND g.level='locality' AND uf.abbreviation=%s AND g.ibge_code=%s''',
            (lead['unit_uf'],str(lead['unit_ibge']))).fetchone()
        if not row: return []
        uf,city=row[0], row[1] if gov=='municipal' else '-'
    return [s for power in powers if applicable(s:=':'.join([gov,power,uf,city]))]


def enqueue_leads(db, leads):
    """Request missing official source routes without promoting any contract into the catalog."""
    from rebuild.listings.source_url_registry import reuse_and_queue
    demand=sorted({s for lead in leads if lead['eligibility']=='signed_recruitment_lead' for s in scopes(db,lead)})
    return {scope:reuse_and_queue(db,scope,date.today())[1] for scope in demand}


def matched_hint(scope, lead, page):
    """Require one labeled legal issuer ID and independent branch evidence for an unspecified municipal power."""
    text=' '.join(DirectoryLinks(page.decode('utf-8')).text)
    ids={re.sub(r'[./-]','',value).upper() for value in CNPJ.findall(text)}
    if ids!={lead['issuer_cnpj']}: return False
    if lead['power']!='N': return True
    # A procurement unit may omit its power. A generic municipal portal cannot establish it.
    words=normalized(text)
    executive=bool(re.search(r'\b(?:prefeitura municipal|poder executivo municipal)\b',words))
    legislative=bool(re.search(r'\b(?:camara municipal|poder legislativo municipal)\b',words))
    return executive != legislative and scope.split(':')[1] == ('executive' if executive else 'legislative')


def current_hints(db, scope, day, reference, fetch):
    """Select current signed legal entities belonging to this exact independently checked official authority."""
    from rebuild.listings.source_url_registry import current
    candidates=[r for r in lead_handoff(db,day-timedelta(days=30),day)
                if r['eligibility']=='signed_recruitment_lead' and scope in scopes(db,r)]
    if not candidates or not any(kind=='orgao' and url==reference for kind,url,_ in current(db,scope)):
        return []
    # Older scout installations share the same history relation and expose current() without a date filter.
    if not db.execute('''SELECT 1 FROM public.dentro_iaia_official_source_history WHERE scope=%s
            AND kind='orgao' AND url=%s AND observed_on BETWEEN %s::date-30 AND %s LIMIT 1''',
            (scope,reference,day,day)).fetchone():
        return []
    try:
        page=fetch(reference,monotonic()+15)
        if page.status!=200 or page.url!=reference:return []
        exact=[r for r in candidates if matched_hint(scope,r,page.raw)]
    except (OSError,UnicodeError,ValueError):
        return []
    # Multiple contemporaneous organizers for this authority need contest-specific evidence.
    if len({r['supplier_cnpj'] for r in exact})!=1:return []
    return [{k:r[k] for k in ('control','supplier','issuer_cnpj','supplier_cnpj','url','sha256')} for r in exact[:3]]
