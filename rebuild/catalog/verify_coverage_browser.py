"""Exercise the public coverage view using the built source inventory and isolated HTTP responses."""

import argparse
from collections import Counter
import json
from pathlib import Path
from unicodedata import combining, normalize
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from rebuild.catalog.verify_catalog_filters_browser import FIXTURE_ORIGIN, serve


def folded(text):
    return ''.join(c for c in normalize('NFD', text.lower()) if not combining(c))


def check_filters(view, rows):
    scope, name, uf, status = next(row for row in rows if row[0].startswith('municipal:legislative:')
                                  and folded(row[1]) != row[1].lower())
    place = view.get_by_label('Localidade', exact=True)
    place.fill(folded(name))
    for label, value in [('Esfera', 'municipal'), ('UF', uf), ('Poder ou instituição', scope.split(':')[1]),
                         ('Situação da fonte', status)]:
        view.get_by_role('combobox', name=label, exact=True).select_option(value)
    expected = [row for row in rows if row[0].startswith('municipal:legislative:') and row[2] == uf
                and row[3] == status and folded(name) in folded(row[1])]
    results = view.locator('tbody tr')
    expect(results).to_have_count(min(20, len(expected)))
    expect(results.filter(has_text=f'{name} · {uf}')).to_have_count(1)
    absent = 'localidade-inexistente-no-teste'
    assert all(absent not in folded(row[1]) for row in rows)
    place.fill(absent)
    expect(results).to_have_count(0)
    expect(view.get_by_text('0 recortes encontrados')).to_be_visible()
    view.get_by_role('button', name='Limpar filtros').click()
    expect(place).to_have_value('')


def exercise(page, dist):
    snapshot = json.loads((dist / 'cobertura.json').read_text())
    rows = snapshot['rows']
    totals = Counter(row[3] for row in rows)
    requests, api_failures = [], []

    def respond(route):
        if urlsplit(route.request.url).path == '/cobertura.json':
            requests.append(route.request.url)
            if len(requests) == 2:
                return route.fulfill(status=503)
            if len(requests) == 3:
                return route.fulfill(content_type='text/html', body=(dist / 'index.html').read_bytes())
        return serve(route, dist, api_failures)

    page.route('**/*', respond)
    page.goto(FIXTURE_ORIGIN)
    expect(page.get_by_role('heading', name='Guia de concursos')).to_be_visible()
    assert requests == []
    page.get_by_role('link', name='Cobertura', exact=True).click()
    view = page.get_by_role('region', name='Cobertura das fontes oficiais')
    expect(view.locator('tbody tr')).to_have_count(20)
    expect(view.get_by_text('horário de Brasília', exact=False)).to_be_visible()
    for state, count in totals.items():
        expect(view.locator(f'.coverage-summary [data-state="{state}"] strong')).to_have_text(f'{count:,}'.replace(',', '.'))
    assert len(requests) == 1 and sum(totals.values()) == len(rows)
    first_page = view.locator('tbody').inner_text()
    view.get_by_role('button', name='Próxima').press('Enter')
    expect(view.locator('.coverage-pagination')).to_contain_text('Página 2 de')
    assert first_page != view.locator('tbody').inner_text()
    check_filters(view, rows)
    expect(view.get_by_text(f"{len(rows):,} recortes encontrados".replace(',', '.'))).to_be_visible()
    page.reload()
    view.get_by_role('button', name='Tentar novamente').click()
    expect(view.get_by_role('status')).to_contain_text('Não foi possível carregar')
    expect(view.locator('tbody tr')).to_have_count(0)
    view.get_by_role('button', name='Tentar novamente').click()
    expect(view.locator('tbody tr')).to_have_count(20)
    assert len(requests) == 4


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', type=Path, required=True)
    parser.add_argument('--executable', type=Path)
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.executable)
        exercise(browser.new_page(), args.dist.resolve())
        browser.close()
        print('PASS: lazy coverage, inventory totals, keyboard pagination, scoped search, empty results, reset and retry')
