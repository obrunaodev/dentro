const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

const fixture = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures/ingestion-v2-catalog.json'), 'utf8'));

function loadTypeScript(filename) {
  const source = fs.readFileSync(filename, 'utf8').replace('import.meta.env.VITE_API_BASE_URL', "''");
  const code = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exported = {};
  new Function('require', 'exports', code)(require, exported);
  return exported;
}

async function readCatalog(payload) {
  const original = global.fetch;
  global.fetch = async () => ({ status: 200, ok: true, json: async () => payload });
  try {
    const { api } = loadTypeScript(path.join(__dirname, '../src/api.ts'));
    return await api.catalog();
  } finally { global.fetch = original; }
}

test('accepts the actual v2 backend catalog without legacy opening-document metadata', async () => {
  const result = await readCatalog(structuredClone(fixture));
  assert.equal(result.items.length, 2);
  assert.deepEqual(result, fixture);
  assert.equal(result.items[0].details.notice_url, undefined);
  assert.equal(result.items[0].details.it_roles[0].page, 1);
});

test('rejects malformed v2 identities and unsafe or incomplete cited role evidence', async () => {
  const changes = [
    details => { details.ingestion_version = '2'; },
    details => { details.ingestion_version = 3; },
    details => { details.workspace_id = 'another-contest'; },
    details => { delete details.workspace_id; },
    details => { details.notice_id = 123; },
    details => { details.notice_id = ''; },
    details => { details.it_roles = [null]; },
    details => { delete details.it_roles; },
    details => { details.it_roles[0].source_url = 'javascript:alert(1)'; },
    details => { details.it_roles[0].source_url = 'http://files.example.org/notice.pdf'; },
    details => { details.it_roles[0].source_url = 'https://user:password@files.example.org/notice.pdf'; },
    details => { details.it_roles[0].sha256 = 'not-a-content-hash'; },
    details => { delete details.it_roles[0].text_sha256; },
    details => { details.it_roles[0].unit_key = ''; },
    details => { details.it_roles[0].page = 0; },
    details => { details.it_roles[0].page = '1'; },
    details => { details.it_roles[0].passage = ''; },
    details => { details.it_roles[0].title = ''; },
    details => { details.identity_evidence.record_revision = 0; },
    details => { details.identity_evidence = []; },
    details => { details.institution_id = 123; },
    details => { details.original_published_at = 'not-a-date'; },
    details => { details.notice_url = 'javascript:alert(1)'; },
    details => { details.diary_origin = { act_url: 'javascript:alert(1)' }; },
    details => { details.banca = { name: 'Organizadora', source_url: 'javascript:alert(1)' }; },
  ];
  for (const change of changes) {
    const payload = structuredClone(fixture);
    change(payload.items[0].details);
    await assert.rejects(readCatalog(payload), /Evidência|Origem|Banca/);
  }
});

test('rejects an unsafe v2 catalog source without changing legacy validation', async () => {
  const payload = structuredClone(fixture);
  payload.items[0].source_url = 'javascript:alert(1)';
  await assert.rejects(readCatalog(payload), /Evidência/);
});

test('renders cited v2 roles while explicitly leaving the opening document and diary unlinked', () => {
  const { ContestEvidence } = loadTypeScript(path.join(__dirname, '../src/contest-evidence.tsx'));
  const item = structuredClone(fixture.items[0]);
  const markup = renderToStaticMarkup(React.createElement(ContestEvidence, { item }));
  assert.match(markup, /Edital 1\/2026/);
  assert.match(markup, /Analista de informatica/);
  assert.match(markup, /href="https:\/\/files.example.org\/open.pdf"/);
  assert.match(markup, /Conferir fonte do cargo/);
  assert.match(markup, /página 1/);
  assert.match(markup, /Documento de abertura ainda não vinculado/);
  assert.match(markup, /Publicação inicial no diário ainda não vinculada/);
  assert.doesNotMatch(markup, /Conferir no edital/);
  assert.doesNotMatch(markup, /Consultar edital de abertura/);
});

test('v2 authorizations keep unconfirmed roles and opening evidence explicit', async () => {
  const payload = structuredClone(fixture);
  const item = payload.items[0];
  item.status = 'authorized';
  item.role_status = 'unconfirmed';
  item.profile_analysis_allowed = false;
  item.workplace = null;
  item.regime = 'unknown';
  delete item.lifecycle;
  item.details.institution_id = null;
  item.details.original_published_at = null;
  item.details.notice_url = null;
  item.details.notice_id = null;
  item.details.it_roles = [];
  await readCatalog(payload);
  const { ContestEvidence } = loadTypeScript(path.join(__dirname, '../src/contest-evidence.tsx'));
  const markup = renderToStaticMarkup(React.createElement(ContestEvidence, { item }));
  assert.match(markup, /Cargos de TI ainda não confirmados/);
  assert.match(markup, /Documento de abertura ainda não vinculado/);
  assert.doesNotMatch(markup, /href=/);
});


test('validates the optional catalog publication flag without breaking old responses', async () => {
  for (const pending of [true, false, undefined]) {
    const payload = { ...structuredClone(fixture), catalog_pending: pending };
    assert.deepEqual(await readCatalog(payload), payload);
  }
  for (const pending of ['true', 1, null, {}]) {
    await assert.rejects(readCatalog({ ...structuredClone(fixture), catalog_pending: pending }), /Situação da publicação inválida/);
  }
});
