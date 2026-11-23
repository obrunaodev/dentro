"""Qualify an edition through the public SINJ directory and its advertised data feed."""
from datetime import date, datetime, timedelta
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


def _editions(data, source, first, last, *, regular_filename=None):
    results = json.loads(data)['hits']
    if type(results['total']) is not int or not 0 <= results['total'] == len(results['hits']) <= 300:
        raise ValueError('sinj_archive_month_incomplete')
    choices = {}
    for hit in results['hits']:
        row, = hit['fields']['partial']
        if row['nm_tipo_fonte'] != source:
            raise ValueError('sinj_archive_mixed_journals')
        day = datetime.strptime(row['dt_assinatura'],'%d/%m/%Y').date()
        if not first <= day <= last:
            continue
        number = row['nr_diario']
        files = [item['arquivo_diario'] for item in row.get('arquivos',())] or [row['ar_diario']]
        kind = row['nm_tipo_edicao']
        marker = 'integra' if kind == 'Normal' else 'edicao extra' if kind == 'Extra' else None
        full = {str(UUID(item['id_file'])) for item in files
                if marker and item.get('id_file') and marker in normalized(item.get('filename') or '')}
        # Some regular editions advertise a generic filename for the sole complete file.
        if (not full and kind == 'Normal' and len(files) == 1
                and row.get('secao_diario') == '1, 2 e 3' and not row.get('st_suplemento')
                and files[0].get('id_file')):
            full.add(str(UUID(files[0]['id_file'])))
        if (not full and regular_filename and kind == 'Normal' and len(files) == 1
                and type(number) is int and files[0].get('id_file')
                and files[0].get('filename') == regular_filename.format(year=day.year, number=number)):
            full.add(str(UUID(files[0]['id_file'])))
        if type(number) is not int or number < 1 or len(full) != 1:
            raise ValueError('sinj_archive_edition_file_unqualified')
        choices.setdefault(day,set()).add((number,full.pop(),kind))
    return choices


def _edition(data, source, today):
    choices = {day: {(number,key) for number,key,kind in entries if kind == 'Normal'}
               for day,entries in _editions(data,source,today.replace(day=1),today).items()}
    choices = {day: entries for day,entries in choices.items() if entries}
    if not choices or len(choices[max(choices)]) != 1:
        raise ValueError('sinj_archive_edition_ambiguous')
    day = max(choices)
    number, identity = next(iter(choices[day]))
    return day,number,identity


def _directory(config, fetch, deadline):
    directory = config['url']
    raw = _body(directory,fetch,deadline)
    listing, download, key = _launch(raw.decode('utf-8'),directory,config['journal'])
    if any(urlsplit(url).netloc != urlsplit(directory).netloc for url in (listing,download)):
        raise ValueError('sinj_archive_authority_changed')
    return raw, listing, download, key


def _index(listing, key, day):
    return listing+'?'+urlencode(dict(iDisplayStart=0,iDisplayLength=300,tipo_pesquisa='diretorio_diario',
                                     ch_tipo_fonte=key,ano=day.year,mes=day.month))


def _edition_pages(config, evidence_dir, deadline, fetch, day, number, identity, download, extract):
    """Read one advertised edition and retain the bytes only after confirming its cover."""
    url = download+'?'+urlencode({'id_file':identity})
    pdf = _body(url,fetch,deadline)
    pages = extract(pdf,deadline)
    cover = normalized(pages[0][:14000])
    if (normalized(config['masthead']) not in cover
            or not re.search(rf'\bn[º°o]\s*{number}\b',cover)
            or not re.search(r'\b0?'+re.escape(normalized(portuguese_date(day)))+r'\b',cover)):
        raise ValueError('sinj_archive_edition_cover_mismatch')
    return {'edition_url':url,'edition_sha256':retain(evidence_dir,pdf),
            'number':number,'date':day.isoformat()}, pages


def scan(config, evidence_dir, deadline, fetch, window, *, extract=_pdf_text):
    """Read exact-window editions, preserving extras and withholding mismatched PDFs."""
    first,last = window
    if not timedelta(0) <= last-first <= timedelta(days=6):
        raise ValueError('SINJ scan requires a window of at most seven days')
    raw,listing,download,key = _directory(config,fetch,deadline)
    directory_hash = retain(evidence_dir,raw)
    months = sorted({(first+timedelta(days=i)).replace(day=1) for i in range((last-first).days+1)})
    for month in months:
        index = _index(listing,key,month)
        rows = _body(index,fetch,deadline)
        index_hash = retain(evidence_dir,rows)
        for day,entries in sorted(_editions(rows,config['journal'],first,last,
                                                       regular_filename=config.get('regular_filename')).items()):
            if day.replace(day=1) != month:
                raise ValueError('sinj_archive_edition_outside_month')
            for number,identity,kind in sorted(entries):
                evidence = {'directory':config['url'],'directory_sha256':directory_hash,
                            'month_index':index,'index_sha256':index_hash,'edition_type':kind}
                proof,pages = _edition_pages(config,evidence_dir,deadline,fetch,day,number,identity,download,extract)
                yield {**evidence,**proof}, pages


def qualify(config, evidence_dir, deadline, fetch, *, today=None, extract=_pdf_text):
    """Fetch a dynamically listed current edition and verify its printed date and number."""
    today = date.today() if today is None else today
    raw,listing,download,key = _directory(config,fetch,deadline)
    index = _index(listing,key,today)
    rows = _body(index,fetch,deadline)
    day,number,identity = _edition(rows,config['journal'],today)
    proof,_ = _edition_pages(config,evidence_dir,deadline,fetch,day,number,identity,download,extract)
    return {'directory':config['url'],'directory_sha256':retain(evidence_dir,raw),
            'month_index':index,'index_sha256':retain(evidence_dir,rows),**proof}
