"""Verify catalog delivery and withdrawal in one isolated signed-in browser tab."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time


def wait_marker(directory, name):
    """Wait for the isolated operator to confirm a committed transport step."""
    deadline = time.monotonic() + 75
    while not (directory / name).is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError(name)
        time.sleep(0.2)


def check_browser(page, origin, fixture, markers):
    """Exercise actual browser reads, then replay an expiring response at the HTTP boundary."""
    from playwright.sync_api import expect

    page.clock.install()
    page.goto(origin, wait_until='domcontentloaded')
    page.get_by_label('Usuário').fill(fixture['login'])
    page.get_by_label('Senha').fill(fixture['password'])
    page.get_by_role('button', name='Entrar').click()
    expect(page.get_by_text('Conta: '+fixture['login'], exact=True)).to_be_visible()
    heading = page.get_by_role('heading', name=fixture['offering_heading'], exact=True)
    expect(page.get_by_text('Nenhuma vaga verificada disponível nesta prévia.')).to_be_visible()
    page.evaluate('window.dentroPreviewTab = 1')
    (markers / 'browser-ready').touch()
    wait_marker(markers, 'publication-acked')
    page.clock.run_for(61_000)
    expect(heading).to_have_count(1)
    expect(page.get_by_role('link', name='Retificação na banca')).to_be_visible()
    snapshot = page.request.get(origin+'/api/catalog/reviewed').json()
    assert len(snapshot['items']) == 1
    (markers / 'browser-published').touch()
    wait_marker(markers, 'hold-acked')
    page.clock.run_for(61_000)
    expect(heading).to_have_count(0)
    assert page.evaluate('window.dentroPreviewTab') == 1
    print('PASS: signed-in tab showed the publication and hold without navigation', flush=True)
    check_expiry(page, heading, snapshot)


def check_expiry(page, heading, snapshot):
    """An expired response cannot revive a row after its on-screen authority expires."""
    from playwright.sync_api import expect

    now = page.evaluate('Date.now()')
    snapshot['items'][0]['authority_expires_at'] = datetime.fromtimestamp((now+3000)/1000, timezone.utc).isoformat()
    page.route('**/api/catalog/reviewed', lambda route: route.fulfill(json=snapshot))
    page.evaluate('document.dispatchEvent(new Event("visibilitychange"))')
    expect(heading).to_have_count(1)
    page.clock.run_for(3100)
    expect(heading).to_have_count(0)
    with page.expect_response('**/api/catalog/reviewed'):
        page.evaluate('document.dispatchEvent(new Event("visibilitychange"))')
    expect(page.get_by_text('Nenhuma vaga verificada disponível nesta prévia.')).to_be_visible()
    expect(heading).to_have_count(0)
    print('PASS: expiry removed the row and an expired HTTP response kept it hidden', flush=True)


def main():
    """Run with the existing isolated Chromium runtime and a private fixture file."""
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin', default='http://127.0.0.1:8080')
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--markers', type=Path, required=True)
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=['--no-sandbox'])
        try:
            check_browser(browser.new_page(), args.origin, json.loads(args.fixture.read_bytes()), args.markers)
        finally:
            browser.close()


if __name__ == '__main__':
    main()
