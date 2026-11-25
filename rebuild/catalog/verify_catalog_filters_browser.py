"""Exercise city selection and responsive filters against an isolated catalog build."""

import argparse
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright


STATES = [{'id': '31', 'name': 'Minas Gerais'}, {'id': '33', 'name': 'Rio de Janeiro'}]
FIXTURE_ORIGIN = 'http://127.0.0.1:18783'
CITIES = {
    '31': [{'id': f'310000{n}', 'name': f'São Modelo {n}'} for n in range(10)],
    '33': [{'id': '3300001', 'name': 'São Modelo 0'}],
}


def serve(route, dist, failed):
    """Serve the built frontend and its public HTTP contracts entirely inside Chromium."""
    url = urlsplit(route.request.url)
    query = parse_qs(url.query)
    if url.path == '/api/catalog/lotacoes':
        uf = query.get('uf', [None])[0]
        if uf == '33' and not failed:
            failed.append(uf)
            return route.fulfill(status=503)
        return route.fulfill(json={'items': CITIES[uf] if uf else STATES})
    if url.path == '/api/catalog/access':
        return route.fulfill(json={'access': 'pilot', 'scope': []})
    if url.path == '/api/catalog/concursos':
        return route.fulfill(json={'items': [], 'next_cursor': None, 'scope': 'pilot', 'limit': 100})
    if url.path == '/api/account':
        return route.fulfill(status=401)
    file = (dist / (url.path.lstrip('/') or 'index.html')).resolve()
    if file.is_relative_to(dist) and file.is_file():
        return route.fulfill(path=file)
    return route.fulfill(status=404)


def exercise(page):
    panel = page.locator('.catalog-filter-panel')
    state = panel.get_by_label('Procurar cidades em')
    city = panel.get_by_role('searchbox', name='Nome da cidade')
    options = panel.get_by_role('list', name='Cidades encontradas').get_by_role('button')
    chips = panel.get_by_role('list', name='Cidades selecionadas').get_by_role('button')
    page.goto(FIXTURE_ORIGIN)
    expect(panel).to_have_js_property('open', False)
    panel.locator('summary').focus()
    page.keyboard.press('Enter')
    state.select_option('31')
    expect(state).to_have_value('31')
    assert 'lotacao=' not in page.url
    city.fill('sao modelo')
    expect(options).to_have_count(8)
    expect(panel.get_by_text('Exibindo 8 de 10. Refine a busca.')).to_be_visible()
    options.first.press('Enter')
    expect(city).to_be_focused()
    state.select_option('33')
    panel.get_by_role('button', name='Tentar novamente').click()
    city.fill('sao')
    options.first.click()
    expect(chips).to_have_count(2)
    state.select_option('31')
    city.fill('modelo 5')
    options.first.click()
    expect(chips).to_have_count(3)
    expect(panel.get_by_text('3 de 3 cidades. Remova uma para escolher outra.')).to_be_visible()
    assert parse_qs(urlsplit(page.url).query)['lotacao'] == ['3100000,3300001,3100005']
    page.reload()
    panel.locator('summary').click()
    expect(chips).to_have_count(3)
    panel.get_by_role('button', name='Remover São Modelo 0 · Minas Gerais').click()
    expect(panel.get_by_role('button', name='Remover São Modelo 0 · Rio de Janeiro')).to_be_visible()
    expect(city).to_be_focused()
    panel.get_by_role('button', name='Limpar filtros').click()
    expect(state).to_have_value('')
    expect(chips).to_have_count(0)
    assert 'lotacao=' not in page.url
    panel.locator('summary').click()
    expect(panel).to_have_js_property('open', False)
    page.set_viewport_size({'width': 1280, 'height': 780})
    expect(panel).to_have_js_property('open', True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', type=Path, required=True)
    engine = parser.add_mutually_exclusive_group()
    engine.add_argument('--channel')
    engine.add_argument('--executable', type=Path)
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=args.channel, executable_path=args.executable, timeout=15000)
        page = browser.new_page(viewport={'width': 390, 'height': 844})
        failure = []
        page.route('**/*', lambda route: serve(route, args.dist.resolve(), failure))
        exercise(page)
        browser.close()
        print('PASS: keyboard, bounded city search, retry, multi-UF selections, restore, limit and reset')
