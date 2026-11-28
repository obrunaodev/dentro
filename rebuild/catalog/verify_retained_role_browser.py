"""Verify a deployed consultation against an independently checked, immutable role-answer receipt."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error, expect, sync_playwright

from rebuild.catalog.verify_offline_consultation_browser import open_brief


def original_pages(context, base, oracle, extractor):
    """Read all retained revisions through Dentro and independently extract their physical PDF pages."""
    pages = {}
    for digest, record in oracle['archive_verification'].items():
        url = f"{base}/api/catalog/document/{record['contest']}/{record['act']}/original"
        reply = context.request.get(url, params={'version': digest}, max_redirects=0)
        assert reply.status == 200, (record['title'], reply.status)
        body = reply.body()
        assert body.startswith(b'%PDF-') and hashlib.sha256(body).hexdigest() == digest
        parsed = subprocess.run([extractor, '-layout', '-', '-'], input=body, capture_output=True,
                                timeout=60, check=True).stdout.decode().split('\f')
        if parsed[-1] == '':
            parsed.pop()
        assert len(parsed) == record['pdf_pages'], record['title']
        pages[digest] = parsed
        reply.dispose()
    return pages


def publisher_probe(context, url, blocked):
    """Prove that opening a real publisher URL in this browser produces an offline error."""
    probe = context.new_page()
    try:
        probe.goto(url, timeout=5000)
    except Error as error:
        assert 'ERR_INTERNET_DISCONNECTED' in str(error) and url in blocked
    else:
        raise AssertionError(f'Expected an offline publisher at {url}')
    finally:
        probe.close()


def check_link(page, blockquote, base, contest, citation, originals):
    """Follow the visible citation and verify version, PDF page, literal text and character offset."""
    quote = blockquote.locator('p').text_content()
    assert quote and quote == citation['quote']
    with page.expect_popup() as opened:
        blockquote.get_by_role('link').click()
    tab = opened.value
    try:
        doc = tab.locator('article.official-document')
        expect(doc.locator('pre')).to_be_visible()
        parsed = urlsplit(tab.url)
        assert parsed[:2] == urlsplit(base)[:2]
        params = parse_qs(parsed.query)
        number, digest, offset = citation['page'], citation['digest'], citation['offset']
        assert params['edital'] == [contest + '/' + citation['act']]
        assert params['pagina'] == [str(number)] and params['versao'] == [digest]
        assert params.get('attachment', ['']) == [citation['attachment']]
        download = doc.get_by_role('link', name='Baixar original arquivado').get_attribute('href')
        assert parse_qs(urlsplit(download).query)['version'] == [digest]
        source = doc.get_by_role('link', name='Fonte oficial').get_attribute('href')
        assert source and urlsplit(source).netloc != parsed.netloc
        stored = doc.locator('pre').text_content()
        assert stored[offset:offset + len(quote)] == quote, (digest, number, offset, 'reader')
        assert ' '.join(quote.split()) in ' '.join(originals[digest][number - 1].split()), (digest, number, 'PDF')
        return {'url': tab.url, 'title': citation['title'], 'digest': digest, 'act': citation['act'],
                'page': number, 'offset': offset, 'quote': quote, 'basis': citation['basis'],
                'reader_exact': True, 'pdf_page_match': True}, source
    finally:
        tab.close()


def assert_expected(expected, checked):
    """Require every independently verified primary and supporting fact at its archived location."""
    for reference in expected:
        # A longer model span is valid if it contains the verified quotation at its original offset.
        matching = [actual for actual in checked
                    if all(actual[k] == reference[k] for k in ('digest', 'act', 'page', 'basis'))]
        assert any(actual['offset'] <= reference['offset']
                   and actual['quote'][reference['offset']-actual['offset']:][:len(reference['quote'])] == reference['quote']
                   for actual in matching), (reference['title'], reference['page'], reference['basis'])


def ask(page, base, case, originals, probed, blocked):
    contest, question = case['input']['contest'], case['input']['question']
    brief = open_brief(page, base, contest)
    brief.get_by_label('Sua pergunta sobre este concurso').fill(question)
    start = monotonic()
    with page.expect_response(lambda r: r.url == base + '/api/catalog/consultation/' + contest,
                              timeout=125000) as received:
        brief.get_by_role('button', name='Perguntar').click()
    reply = received.value
    assert reply.status == 200, (case['case'], reply.status)
    answer = reply.json()
    seconds = round(monotonic() - start, 2)
    assert answer['mode'] == 'qwen', (case['case'], answer['mode'])
    expect(brief.get_by_text('Resposta citada pelo assistente.', exact=True)).to_be_visible()
    quotes = brief.locator('blockquote')
    expect(quotes).to_have_count(len(answer['citations']))
    checked = []
    for idx, citation in enumerate(answer['citations']):
        actual, source = check_link(page, quotes.nth(idx), base, contest, citation, originals)
        if urlsplit(source).netloc not in probed:
            publisher_probe(page.context, source, blocked)
            probed.add(urlsplit(source).netloc)
        checked.append(actual)
    assert_expected(case['citations'][:1], checked[:1])
    assert_expected(case['citations'], checked)
    return {'case': case['case'], 'contest': contest, 'question': question, 'mode': answer['mode'],
            'seconds': seconds, 'citations': checked}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True)
    parser.add_argument('--oracle', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--pdftotext', default='pdftotext')
    parser.add_argument('--executable', type=Path)
    parser.add_argument('--case', action='append', dest='cases')
    args = parser.parse_args()
    base, oracle = args.base.rstrip('/'), json.loads(args.oracle.read_text())
    selected = [c for c in oracle['queries'] if not args.cases or c['case'] in args.cases]
    if not selected or args.cases and set(args.cases) != {c['case'] for c in selected}:
        parser.error('Unknown or missing question selection')
    blocked, probed = set(), set()
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=args.executable)
        with browser.new_context(service_workers='block') as context:
            def local_only(route):
                if urlsplit(route.request.url)[:2] == urlsplit(base)[:2]:
                    return route.continue_()
                blocked.add(route.request.url)
                return route.abort('internetdisconnected')
            context.route('**/*', local_only)
            page = context.new_page()
            expect.set_options(timeout=20000)
            originals = original_pages(context, base, oracle, args.pdftotext)
            results = {'base': base, 'browser': browser.version, 'retained_originals': sorted(originals),
                       'publisher_probes_blocked': [], 'answers': [], 'complete': False}
            try:
                for case in selected:
                    result = ask(page, base, case, originals, probed, blocked)
                    results['answers'].append(result)
                    print(result['case'], result['mode'], len(result['citations']), result['seconds'], flush=True)
                results['complete'] = True
            finally:
                results['publisher_probes_blocked'] = sorted(probed)
                args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2) + '\n')
        browser.close()


if __name__ == '__main__':
    main()
