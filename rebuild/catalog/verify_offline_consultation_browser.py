"""Verify real archived downloads and a source-cited catalog answer with publisher access disabled."""

import argparse
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import expect, sync_playwright


def open_brief(page, base, contest):
    page.goto(base + '/?' + urlencode({'area': 'todas', 'concurso': contest}))
    brief = page.get_by_role('region', name='Ficha do concurso')
    expect(brief.get_by_role('heading', name='Publicações oficiais')).to_be_visible()
    return brief


def check_document(page, base, fixture, blocked):
    kind, contest, key, expected = fixture
    brief = open_brief(page, base, contest)
    brief.locator(f'ol a[href="/?edital={contest}/{key}"]').click()
    doc = page.locator('article.official-document')
    expect(doc.locator('pre')).to_be_visible()
    source = doc.get_by_role('link', name='Fonte oficial').get_attribute('href')
    assert source and urlsplit(source).netloc != urlsplit(base).netloc
    # Prove the browser's source is inaccessible before exercising the local download.
    assert page.evaluate('(url) => fetch(url).then(() => false, () => true)', source)
    assert source in blocked
    link = doc.get_by_role('link', name='Baixar original arquivado')
    assert parse_qs(urlsplit(link.get_attribute('href')).query)['version'] == [expected]
    with page.expect_download() as received:
        link.click()
    with received.value.path().open('rb') as stream:
        assert stream.read(5) == b'%PDF-'
        stream.seek(0)
        checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
    assert checksum == expected, kind
    return {'kind': kind, 'title': doc.get_by_role('heading', level=2).inner_text(), 'sha256': checksum}


def check_question(page, base, contest, question):
    brief = open_brief(page, base, contest)
    brief.get_by_label('Sua pergunta sobre este concurso').fill(question)
    with page.expect_response(lambda reply: reply.url == base + '/api/catalog/consultation/' + contest) as response:
        brief.get_by_role('button', name='Perguntar').click()
    answer = response.value.json()
    assert response.value.ok and answer.get('citations'), (response.value.status, answer.get('mode'))
    excerpt = brief.locator('blockquote').first
    quote = excerpt.locator('p').text_content()
    link = excerpt.get_by_role('link')
    with page.expect_popup() as popup:
        link.click()
    reader = popup.value
    expect(reader.locator('article.official-document pre')).to_be_visible()
    citation = answer['citations'][0]
    params = parse_qs(urlsplit(reader.url).query)
    assert urlsplit(reader.url).netloc == urlsplit(base).netloc
    assert params['edital'] == [contest + '/' + citation['act']] and params['versao'] == [citation['digest']]
    assert params['pagina'] == [str(citation['page'])] and params.get('attachment', ['']) == [citation['attachment']]
    text = reader.locator('article.official-document pre').text_content()
    assert quote == citation['quote'] == text[citation['offset']:citation['offset'] + len(quote)]
    reader.close()
    return {'mode': answer['mode'], 'citations': len(answer['citations']), 'page': citation['page'],
            'sha256': citation['digest']}


def exercise(browser, base, documents, question):
    with browser.new_context(accept_downloads=True, service_workers='block') as context:
        blocked = set()
        def local_only(route):
            if urlsplit(route.request.url)[:2] != urlsplit(base)[:2]:
                blocked.add(route.request.url)
                return route.abort('internetdisconnected')
            return route.continue_()
        context.route('**/*', local_only)
        page = context.new_page()
        expect.set_options(timeout=20000)
        receipts = [check_document(page, base, fixture, blocked) for fixture in documents]
        contest = next(item[1] for item in documents if item[0] == 'opening')
        return {'documents': receipts, 'consultation': check_question(page, base, contest, question),
                'blocked_publishers': len({urlsplit(url).netloc for url in blocked})}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True)
    parser.add_argument('--document', action='append', nargs=4, metavar=('KIND','CONTEST','ACT','SHA256'), required=True)
    parser.add_argument('--question', required=True)
    parser.add_argument('--executable', type=Path)
    args = parser.parse_args()
    if {item[0] for item in args.document} != {'opening','annex','amendment'}:
        parser.error('Supply the observed opening, annex and amendment as separate verified originals')
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=args.executable)
        print(json.dumps(exercise(browser, args.base.rstrip('/'), args.document, args.question), ensure_ascii=False))
        browser.close()
