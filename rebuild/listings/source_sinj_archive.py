"""Qualify an edition through the public SINJ directory and its advertised data feed."""
from datetime import date, datetime
import json
import re
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from rebuild.blind.handoff_html import normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.listings.range_content import _pdf_text
from rebuild.listings.range_http import retain
from rebuild.publishers.publisher import portuguese_date


def _body(url, fetch, deadline):
    response = fetch(url,deadline)
    if response.url != url or response.status != 200 or not response.raw:
        raise ValueError('sinj_archive_response_unqualified')
    return response.raw


def _launch(html, directory, source):
    listing = re.findall(r'sUrl:\s*"([./a-zA-Z]+/DiarioConsulta\.ashx)\?[^"]+"',html)
    choices = re.findall(r'var tiposDeFonte\s*=\s*(\{[^\n]+\});',html)
    downloads = re.findall(r'href="(\./BaixarArquivoDiario\.aspx)\?id_file=',html)
    if len(set(listing)) != 1 or len(choices) != 1 or len(set(downloads)) != 1:
        raise ValueError('sinj_archive_protocol_changed')
    keys = {row['ch_tipo_fonte'] for row in json.loads(choices[0])['results']
            if row['nm_tipo_fonte'] == source}
    if len(keys) != 1:
        raise ValueError('sinj_archive_journal_ambiguous')
    return canonical_url(listing[0],directory), canonical_url(downloads[0],directory), keys.pop()


def _edition(data, source, today):
    results = json.loads(data)['hits']
    if type(results['total']) is not int or not 1 <= results['total'] == len(results['hits']) <= 300:
        raise ValueError('sinj_archive_month_incomplete')
    choices = {}
    for hit in results['hits']:
        row, = hit['fields']['partial']
        if row['nm_tipo_fonte'] != source:
            raise ValueError('sinj_archive_mixed_journals')
        day = datetime.strptime(row['dt_assinatura'],'%d/%m/%Y').date()
        if row['nm_tipo_edicao'] != 'Normal' or day > today or (day.year,day.month) != (today.year,today.month):
            continue
        number = row['nr_diario']
        files = [item['arquivo_diario'] for item in row.get('arquivos',())] or [row['ar_diario']]
        full = {str(UUID(item['id_file'])) for item in files
                if item.get('id_file') and 'integra' in normalized(item.get('filename') or '')}
        if type(number) is int and number > 0 and len(full) == 1:
            choices.setdefault(day,set()).add((number,full.pop()))
    if not choices or len(choices[max(choices)]) != 1:
        raise ValueError('sinj_archive_edition_ambiguous')
    day = max(choices)
    number, identity = next(iter(choices[day]))
    return day,number,identity


def qualify(config, evidence_dir, deadline, fetch, *, today=None, extract=_pdf_text):
    """Fetch a dynamically listed current edition and verify its printed date and number."""
    today = date.today() if today is None else today
    directory, source = config['url'], config['journal']
    raw = _body(directory,fetch,deadline)
    listing, download, key = _launch(raw.decode('utf-8'),directory,source)
    if any(urlsplit(url).netloc != urlsplit(directory).netloc for url in (listing,download)):
        raise ValueError('sinj_archive_authority_changed')
    index = listing+'?'+urlencode(dict(iDisplayStart=0,iDisplayLength=300,tipo_pesquisa='diretorio_diario',
                                      ch_tipo_fonte=key,ano=today.year,mes=today.month))
    rows = _body(index,fetch,deadline)
    day,number,identity = _edition(rows,source,today)
    url = download+'?'+urlencode({'id_file':identity})
    pdf = _body(url,fetch,deadline)
    cover = normalized(extract(pdf,deadline)[0][:14000])
    if (normalized(config['masthead']) not in cover
            or not re.search(rf'\bn[º°o]\s*{number}\b',cover)
            or not re.search(r'\b0?'+re.escape(normalized(portuguese_date(day)))+r'\b',cover)):
        raise ValueError('sinj_archive_edition_cover_mismatch')
    return {'directory':directory,'directory_sha256':retain(evidence_dir,raw),
            'month_index':index,'index_sha256':retain(evidence_dir,rows),
            'edition_url':url,'edition_sha256':retain(evidence_dir,pdf),
            'number':number,'date':day.isoformat()}
