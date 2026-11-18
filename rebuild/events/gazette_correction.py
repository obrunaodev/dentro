"""Match an explicit DOU republication note to the exact earlier printed act."""

from datetime import datetime
import re
from urllib.parse import urlsplit


def prior_locator(text):
    """Read a closing republication note naming the erroneous DOU date, section and page."""
    if not isinstance(text,str) or not text.strip():
        return None
    match = re.fullmatch(r'(?:\(\*+\)\s*)?republicad[ao] por ter saído no DOU de '
                         r'(\d{1,2}/\d{1,2}/\d{4}),\s*seção\s+([123]),\s*pág(?:ina|\.)\s*'
                         r'([1-9]\d{0,4}),\s*com incorreção\.',text.splitlines()[-1].strip(),re.I)
    if not match:
        return None
    try:
        stamp = datetime.strptime(match[1],'%d/%m/%Y').date().isoformat()
    except ValueError:
        return None
    return {'day':stamp,'section':'DO'+match[2],'page':match[3]}


def supersedes(new, old):
    """Require equal signed act identity and employer plus an exact distinct cited DOU locator."""
    prior = new['facts'].get('corrects_dou_locator')
    if prior is None or new['identity'] != old['identity'] or new['beneficiary'] != old['beneficiary']:
        return False
    if (new['lifecycle'] != old['lifecycle'] or new['published_on'] < old['published_on']
            or new['source']['url'] == old['source']['url']
            or any(urlsplit(row['source']['url']).netloc != 'www.in.gov.br' for row in (new,old))):
        return False
    section = old['facts'].get('official_section')
    if section is None:
        # Older receipts omitted section. Only the exact, independently replayed original can fill it.
        if new['facts'].get('corrects_document_digest') != old['source']['document_digest']:
            return False
        section = prior['section']
    return prior == {'day':old['published_on'],'section':section,
                     'page':old['facts'].get('official_locator',{}).get('page')}
