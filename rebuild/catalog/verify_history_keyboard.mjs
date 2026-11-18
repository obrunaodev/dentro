import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createRequire} from 'node:module';

const [origin, fixturePath] = process.argv.slice(2);
if (!origin || !fixturePath) {
  throw new Error('Usage: node verify_history_keyboard.mjs <isolated-origin> <private-fixture.json>');
}
const {chromium} = createRequire(import.meta.url)('playwright');
const {login, password, offering_id: offeringId} = JSON.parse(await readFile(fixturePath, 'utf8'));
const references = '**/api/catalog/references?*';
const browser = await chromium.launch({channel: 'chrome'});

try {
  const page = await browser.newPage();
  await page.clock.install();
  await page.goto(new URL('/?historico=1', origin).href);
  await page.getByLabel('Usuário').fill(login);
  await page.getByLabel('Senha').fill(password);
  await page.getByRole('button', {name: 'Entrar', exact: true}).click();

  const history = page.getByRole('region', {name: 'Histórico de referências'});
  const detailPath = `/?referencia=${encodeURIComponent(offeringId)}`;
  const linkSelector = `a[href="${detailPath}"]`;
  const link = history.locator(linkSelector);
  const itLabel = 'Classificação de TI a confirmar';
  await link.waitFor();
  const card = history.getByRole('article').filter({has: page.locator(linkSelector)});
  await card.getByText(itLabel, {exact: true}).waitFor();
  await link.evaluate(node => {
    const links = [...node.closest('section').querySelectorAll('article a')];
    const previous = links[links.indexOf(node) - 1] || document.querySelector('nav[aria-label="Catálogo"] a');
    previous.focus();
    window.dentroFocusedLink = node;
  });
  await page.keyboard.press('Tab');
  const linkHasFocus = () => page.evaluate(() => document.activeElement === window.dentroFocusedLink);
  assert.ok(await linkHasFocus(), 'Tab reached the exact historical offering');

  const received = Promise.withResolvers();
  const release = Promise.withResolvers();
  await page.route(references, async route => {
    try {
      const response = await route.fetch();
      received.resolve(response.status());
      await release.promise;
      await route.fulfill({response});
    } catch (error) {
      received.reject(error);
      await route.abort();
    }
  }, {times: 1});
  const settled = page.waitForResponse(references);
  try {
    await page.clock.runFor(60_000);
    assert.equal(await received.promise, 200);
    assert.ok(await linkHasFocus(), 'The focused link remained mounted during the pending recheck');
  } finally {
    release.resolve();
    await (await settled).finished();
  }
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  assert.ok(await linkHasFocus(), 'The unchanged response preserved the focused link');
  console.log('PASS: a keyboard-focused offering link stayed mounted through a same-tab refresh.');

  await page.route(references, route => route.fulfill({status: 503}), {times: 1});
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await history.getByText('Não foi possível consultar o histórico.', {exact: true}).waitFor();
  assert.equal(await history.getByRole('article').count(), 0);
  console.log('PASS: a failed recheck cleared the historical page in the same tab.');

  await page.goto(new URL(detailPath, origin).href);
  const detail = page.getByRole('article', {name: 'Referência histórica oficial'});
  await detail.getByText(itLabel, {exact: true}).waitFor();
  console.log('PASS: the historical list card and detail display the IT status on the same offering.');
} finally {
  await browser.close();
}
