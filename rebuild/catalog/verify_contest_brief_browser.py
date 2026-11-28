"""Verify shareable contest briefs and revocation in an isolated Chromium session."""

import argparse
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from playwright.sync_api import expect, sync_playwright

from rebuild.catalog.verify_catalog_filters_browser import FIXTURE_ORIGIN, serve


def row(number):
    identifier = f'{number:02d}/2026'
    act = {'act_id': str(number) * 64, 'kind': 'edital_abertura', 'identifier': identifier,
           'stage': 'edital_published', 'published_on': '2026-11-11',
           'source_url': f'https://orgao.example/edital/{number}'}
    amendment = dict(act, act_id='a' * 64, kind='retificacao', identifier='R1/2026', stage=None,
                     published_on='2026-11-13', source_url=f'https://orgao.example/emenda/{number}')
    return {'contest_id': str(UUID(int=number)), 'revision': 1, 'institution': 'Órgão do teste', 'lifecycle': 'edital_published',
            'acts': [act, amendment], 'lotation_match': 'confirmed', 'pending': [], 'match': 'confirmed',
            'it_status': 'eligible', 'organizer': {'name': 'Banca do teste', 'roles': [{'title': 'Analista', 'vacancies': 2}],
                                                   'source_url': 'https://orgao.example/contrato'}}


def exercise(page, dist):
    # A fresh navigation reads both the access mode and the scoped catalog.
    expect.set_options(timeout=20000)
    records = [row(1), row(2)]
    for index, record in enumerate(records, start=1):
        record['offering_id'] = str(UUID(int=index + 100))
    records[1]['organizer'] = None
    records[1]['acts'][0].update(kind='edital', reader=True)
    requests, response = [], {'status': 200}
    offering_requests, offering_response = [], {'status': 200}

    def handle(route):
        url = urlsplit(route.request.url)
        if url.path == '/api/catalog/concursos':
            requests.append(parse_qs(url.query))
            return route.fulfill(status=response['status'], json={'items': records, 'scope': 'pilot', 'next_cursor': None})
        if url.path.endswith('/executor'):
            assert url.path == '/api/catalog/document/' + records[1]['contest_id'] + '/' + '2' * 64 + '/executor'
            assert parse_qs(url.query)['revision'] == ['1']
            return route.fulfill(json={'executor': {'name': 'Fundação Modelo', 'page': 1, 'version': '3' * 64,
                                                     'event_url': 'https://banca.example/concurso-2'}})
        if url.path.startswith('/api/catalog/references/'):
            offering_id = url.path.rsplit('/', 1)[-1]
            offering_requests.append(offering_id)
            # A reference for another concurso must never describe the currently open brief.
            return route.fulfill(status=offering_response['status'], json={
                'kind': 'historical_reference', 'contest_id': records[0]['contest_id'], 'offering_id': offering_id,
                'selection_eligible': False, 'offering': {'title': 'Analista', 'area': None, 'specialty': 'Sistemas'},
                'source': {'source_url': 'https://orgao.example/edital/1'}})
        return serve(route, dist, ['33'])

    page.route('**/*', handle)
    base = FIXTURE_ORIGIN + '/?area=todas&lotacao=3100000'
    page.goto(base)
    first = page.get_by_role('link', name='Abrir ficha · Edital 01/2026')
    second = page.get_by_role('link', name='Abrir ficha · Edital 02/2026')
    expect(second).to_be_visible()
    assert offering_requests == []
    count = len(requests)
    first.click()
    brief = page.get_by_role('region', name='Ficha do concurso')
    expect(brief.get_by_role('heading', name='Edital 01/2026')).to_be_focused()
    assert len(requests) == count
    query = parse_qs(urlsplit(page.url).query)
    assert query == {'area': ['todas'], 'lotacao': ['3100000'], 'concurso': [records[0]['contest_id']]}
    expect(brief.get_by_text('São Modelo 0', exact=True)).to_be_visible()
    expect(brief.get_by_text('Analista · Sistemas', exact=True)).to_be_visible()
    expect(brief.get_by_role('link', name='Fonte do cargo na abertura')).to_have_attribute('href', 'https://orgao.example/edital/1')
    offering_response['status'] = 404
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(brief.get_by_text('Analista · Sistemas', exact=True)).to_have_count(0)
    offering_response['status'] = 200
    expect(brief.get_by_text('Data-limite a confirmar no edital e nas retificações.')).to_be_visible()
    expect(brief.get_by_text('Valor por cargo a confirmar na tabela de remuneração vigente.')).to_be_visible()
    expect(brief.get_by_text('Cargos citados no contrato da banca', exact=False)).to_be_visible()
    expect(brief.get_by_text('Inscrições abertas', exact=True)).to_have_count(0)
    publications = brief.locator('ol a')
    expect(publications.first).to_have_attribute('href', 'https://orgao.example/emenda/1')
    expect(publications.last).to_have_attribute('href', 'https://orgao.example/edital/1')
    page.go_back()
    expect(second).to_be_visible()
    second.click()
    direct = page.url
    page.reload()
    expect(brief.get_by_role('heading', name='Edital 02/2026')).to_be_visible()
    expect(brief.get_by_role('link', name='Fundação Modelo')).to_have_attribute('href', 'https://banca.example/concurso-2')
    citation = brief.get_by_role('link', name='Edital, página 1')
    assert parse_qs(urlsplit(citation.get_attribute('href')).query) == {
        'edital': [records[1]['contest_id'] + '/' + '2' * 64], 'pagina': ['1'], 'versao': ['3' * 64]}
    expect(brief.get_by_role('link', name='Consultar referência do edital')).to_be_visible()
    assert records[1]['offering_id'] in offering_requests
    expect(brief.get_by_text('Analista · Sistemas', exact=True)).to_have_count(0)
    expect(brief.get_by_role('link', name='Edital 01/2026')).to_have_count(0)
    page.goto(direct + '&etapa=authorized')
    expect(brief.get_by_text('Esta ficha não está disponível neste recorte.')).to_be_visible()
    page.goto(direct)
    expect(brief.get_by_role('heading', name='Edital 02/2026')).to_be_visible()
    response['status'] = 503
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(brief.get_by_text('Não foi possível carregar a consulta completa.')).to_be_visible()
    expect(brief.get_by_text('Banca do teste')).to_have_count(0)
    records.pop()
    response['status'] = 200
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(brief.get_by_text('Esta ficha não está disponível neste recorte.')).to_be_visible()
    brief.get_by_role('link', name='Voltar à lista', exact=False).click()
    expect(first).to_be_visible()
    expect(second).to_have_count(0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', type=Path, required=True)
    parser.add_argument('--executable', type=Path)
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.executable)
        exercise(browser.new_page(viewport={'width': 1280, 'height': 800}), args.dist.resolve())
        browser.close()
        print('PASS: scoped deep links, distinct openings, no extra catalog request, verified timeline, missing facts and revocation')
