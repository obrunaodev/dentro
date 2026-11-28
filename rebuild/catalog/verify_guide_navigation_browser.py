"""Verify that list filters, shared briefs and the archive agree on which records are visible."""

import argparse
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from rebuild.catalog.verify_catalog_filters_browser import FIXTURE_ORIGIN, serve
from rebuild.catalog.verify_contest_brief_browser import row


def exercise(page, dist):
    records = [row(n) for n in range(1, 5)]
    records[2]['lifecycle'] = 'registration_open'
    records[3].update(match='unresolved', pending=['territory'])
    calls = []

    def respond(route):
        url = urlsplit(route.request.url)
        if url.path == '/api/catalog/concursos':
            params = parse_qs(url.query)
            calls.append(params)
            if params.get('abrangencia') == ['brasil']:
                part = records[2:3] if 'after' in params else records[:1]
                return route.fulfill(json={'items':part,'scope':'nationwide',
                    'next_cursor':None if 'after' in params else records[0]['contest_id']})
            return route.fulfill(json={'items': records, 'next_cursor': None, 'scope': 'pilot'})
        return serve(route, dist, [])

    page.route('**/*', respond)
    page.goto(FIXTURE_ORIGIN + '/')
    articles = page.locator('.institution-group article')
    expect(articles).to_have_count(2)
    page.get_by_role('button', name='Mostrar mais 1 concurso').click()
    expect(articles).to_have_count(3)
    page.get_by_role('button', name='Ver avisos de inscrição').click()
    expect(articles).to_have_count(1)
    expect(articles).to_contain_text('03/2026')
    expect(articles).to_contain_text('Prazo a confirmar')

    page.goto(FIXTURE_ORIGIN + '/?concurso=' + records[3]['contest_id'])
    expect(page.get_by_role('region', name='Ficha do concurso')).to_contain_text('04/2026')
    page.goto(FIXTURE_ORIGIN + '/?encerrados=1')
    page.get_by_role('link', name='Todas as áreas').click()
    expect(page.locator('.result-count')).to_be_visible()
    assert calls[-1]['history'] == ['1'] and calls[-1]['area'] == ['todas']

    page.goto(FIXTURE_ORIGIN + '/?area=todas&ordem=recentes')
    page.get_by_role('link',name='Brasil',exact=True).click()
    expect(page.locator('.institution-group article')).to_contain_text('01/2026')
    assert calls[-1]['area'] == ['todas'] and 'after' not in calls[-1]
    page.get_by_role('link',name='Próxima página').click()
    expect(page.locator('.institution-group article')).to_contain_text('03/2026')
    page.reload()
    expect(page.locator('.institution-group article')).to_contain_text('03/2026')
    assert calls[-1]['after'] == [records[0]['contest_id']]
    assert parse_qs(urlsplit(page.url).query)['ordem'] == ['recentes']
    page.get_by_role('link',name='Arquivo',exact=True).click()
    expect(page.locator('.result-count')).to_be_visible()
    assert calls[-1]['history'] == ['1'] and calls[-1]['area'] == ['todas'] and calls[-1]['abrangencia'] == ['brasil']
    page.get_by_role('link',name='Meu recorte').click()
    expect(page.locator('.result-count')).to_be_visible()
    assert 'abrangencia' not in calls[-1] and 'after' not in calls[-1]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', type=Path, required=True)
    parser.add_argument('--executable', type=Path)
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.executable)
        exercise(browser.new_page(), args.dist.resolve())
        browser.close()
        print('PASS: expandable openings, registration filter, unresolved shared brief and all-area archive')
