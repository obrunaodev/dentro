"""Independently bind the retained DEJT administrative copies to the original index."""
from datetime import date
import re

from range_receipt import digest, require
from range_supplement_receipt import _Markup, _advertises


DEJT = 'https://dejt.jt.jus.br/dejt/'
ADMIN = DEJT + 'f/n/diariocon?pesquisacaderno=A&evento=y'
NOTICES = DEJT + 'f/n/ocorrencias'
MIRROR = 'https://diario.jt.jus.br/cadernos/dejt.html'
KIND = 'dejt_administrative_edition_index'
COURTS = {'federal-labor-judiciary-mg': 3, 'federal-labor-judiciary-df': 10}
NORMAS = 'https://www.trt10.jus.br/normas/'
LEGACY_NORMAS = NORMAS + '?pagina=atos_normativos/index.php'


def verify_index(coverage, root, receipts, bodies):
    region = COURTS.get(root)
    edition = coverage['edition']
    day = date.fromisoformat(edition['disclosed_on'])
    number, year = edition['number'], edition['year']
    stamp = day.strftime('%d/%m/%Y')
    require(region and coverage['court'] == f'trt{region}' and coverage['date_basis'] == 'disclosure_date'
            and coverage['url'] == ADMIN and receipts.get(ADMIN) == (DEJT, coverage['sha256'])
            and day.year == year and re.fullmatch(r'[1-9][0-9]{0,8}', number), 'DEJT administrative index identity differs')
    label = f'Edição {number}/{year} - Caderno do TRT da {region}ª Região - Administrativo'
    markup = _Markup(bodies.read(coverage['sha256']).decode('iso-8859-1').encode())
    scope = markup.one('span', id='corpo:formulario:tabela-jud')
    matching = []
    for row in markup.find('tr', inside=scope):
        fields = [markup.text(field) for field in markup.find('span', inside=row, **{'class': 'af_outputLabel'})]
        if fields == [stamp, label]:
            matching.append(row)
    require(len(matching) == 1, 'DEJT disclosure date and court are absent from their original row')
    return region, day, number


def verify_edition(edition, result, receipts, bodies):
    """Require the exact official administrative row and its published contingency copy."""
    root = result['root']['id']
    index, = [x for x in result['archive_coverage'] if x.get('kind') == KIND]
    region, day, number = verify_index(index, root, receipts, bodies)
    pdf = f'https://diario.jt.jus.br/cadernos/Diario_A_{region:02d}.pdf'
    require(edition['url'] == MIRROR and edition['pdf_url'] == pdf == edition['pdf_final_url']
            and edition['id'] == digest(f'dejt:trt{region}:{number}/{day.year}'.encode())
            and edition['date'] == day.isoformat() and edition['date_basis'] == 'disclosure_date'
            and receipts.get(pdf) == (MIRROR, edition['pdf_sha256']), 'DEJT PDF claim differs from its official row')
    require(receipts[NOTICES][0] == DEJT and receipts[MIRROR][0] == NOTICES
            and _advertises(bodies.read(receipts[DEJT][1]), DEJT, 'a', 'href', NOTICES)
            and _advertises(bodies.read(receipts[NOTICES][1]), NOTICES, 'a', 'href', MIRROR),
            'DEJT contingency publisher is absent from the official navigation')
    stamp = day.strftime('%d/%m/%Y')
    markup = _Markup(bodies.read(receipts[MIRROR][1]).decode('iso-8859-1').encode())
    group = markup.one('div', id='feriadoSel')
    require(markup.text(markup.one('legend', inside=group)) == f'Cadernos do dia {stamp}', 'DEJT mirror disclosure differs')
    title = f'Caderno do TRT da {region}ª Região - Administrativo - Edição {number}/{day.year}'
    links = []
    for row in markup.find('tr', inside=group):
        cells = markup.find('td', inside=row)
        if len(cells) == 2 and markup.text(cells[0]) == title:
            link = markup.one('a', inside=cells[1])
            links.append((markup.text(link), markup.attr(link, 'href')))
    require(links == [('Baixar', f'Diario_A_{region:02d}.pdf')], 'DEJT mirror does not list the exact caderno')


def verify_trt10_legacy_scope(coverage, result, receipts, bodies):
    """Check the court's notice limiting its historical normative repository."""
    current = 'https://atosnormativos.trt10.jus.br/'
    require(result['root']['id'] == 'federal-labor-judiciary-df' and coverage['url'] == LEGACY_NORMAS
            and coverage['status'] == 'observed' and coverage['current_repository'].partition('?')[0] == current,
            'Unexpected public legacy normative source')
    _, key = receipts[LEGACY_NORMAS]
    require(receipts[LEGACY_NORMAS][0] == NORMAS and coverage['pages'] == [{'url': LEGACY_NORMAS, 'sha256': key}]
            and _advertises(bodies.read(receipts[NORMAS][1]), NORMAS, 'a', 'href', LEGACY_NORMAS),
            'Legacy normative source lacks official navigation and retained evidence')
    markup = _Markup(bodies.read(key).decode('iso-8859-1').encode())
    form = markup.one('form', id='trt10Search')
    stamp = date.fromisoformat(coverage['coverage_ends_on']).strftime('%d/%m/%Y')
    prefix = 'Sistema atualizado com atos normativos até ' + stamp
    paragraphs = [p for p in markup.find('p', inside=form) if markup.text(p).startswith(prefix)]
    require(len(paragraphs) == 1 and 'Para documentos posteriores a esse período' in markup.text(paragraphs[0])
            and markup.attr(markup.one('a', inside=paragraphs[0]), 'href') in {current, current.rstrip('/')},
            'Historical normative cutoff differs from the official source notice')
