const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

const source = fs.readFileSync(path.join(__dirname, '../src/catalog-lifecycle.ts'), 'utf8');
const code = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2021 },
}).outputText;
const helpers = import(`data:text/javascript;base64,${Buffer.from(code).toString('base64')}`);

function item(values) {
  return { id: '1', title: 'Concurso público', institution: 'Órgão', jurisdiction: 'federal', status: 'published',
    role_status: 'confirmed_it', workplace: 'DF', regime: 'statutory', source_url: 'https://official.example/edital', ...values };
}

test('counts five distinct stages and never infers contest completion from a closed registration', async () => {
  const { lifecycleCounts, lifecycleStage, lifecycleStages } = await helpers;
  const items = lifecycleStages.map(({ stage }, index) => item({ id: String(index), lifecycle: { stage } }));
  assert.deepEqual(lifecycleCounts(items), { authorized: 1, published: 1, registration_open: 1, registration_closed: 1, finalized: 1 });
  assert.equal(lifecycleStage(item({ status: 'closed', registration_deadline: '2020-01-01' })), 'registration_closed');
  assert.equal(lifecycleStage(item({ status: 'published', lifecycle: { stage: 'exam_completed' } })), 'registration_closed');
  assert.equal(lifecycleStage(item({ status: 'published' })), 'published');
});

test('finds official institution aliases and accent-insensitive multiword searches', async () => {
  const { filterCatalog } = await helpers;
  const bacen = item({ id: 'bacen', institution: 'Banco Central do Brasil', search_aliases: ['Bacen', 'BCB'], status: 'authorized', role_status: 'unconfirmed' });
  const anpd = item({ id: 'anpd', institution: 'Agência Nacional de Proteção de Dados - ANPD', status: 'authorized', role_status: 'unconfirmed' });
  const items = [bacen, anpd, item({ id: 'mg', jurisdiction: 'mg', workplace: 'MG' })];
  for (const query of ['Bacen', 'bcb', 'BANCO df']) assert.deepEqual(filterCatalog(items, query, 'all', 'all').map(({ id }) => id), ['bacen']);
  for (const query of ['anpd', 'protecao dados', 'agência nacional']) assert.deepEqual(filterCatalog(items, query, 'all', 'authorized').map(({ id }) => id), ['anpd']);
});

test('keeps authorization and confirmed-role filters explicit without dropping unconfirmed future opportunities by default', async () => {
  const { filterCatalog } = await helpers;
  const items = [item({ id: 'future', status: 'authorized', role_status: 'unconfirmed' }), item({ id: 'open', lifecycle: { stage: 'registration_open' } })];
  assert.deepEqual(filterCatalog(items, '', 'all', 'authorized').map(({ id }) => id), ['future']);
  assert.deepEqual(filterCatalog(items, '', 'confirmed_it', 'authorized'), []);
  assert.deepEqual(filterCatalog(items, '', 'confirmed_it', 'registration_open').map(({ id }) => id), ['open']);
  assert.deepEqual(filterCatalog(items, '', 'all', 'all').map(({ id }) => id), ['future', 'open']);
});

test('keeps closed contests in the catalog while excluding their personal analysis', async () => {
  const { allowsProfileAnalysis, filterCatalog } = await helpers;
  for (const stage of ['authorized', 'published', 'registration_open']) assert.equal(allowsProfileAnalysis(item({ lifecycle: { stage } })), true);
  for (const stage of ['registration_closed', 'finalized', 'exam_completed']) assert.equal(allowsProfileAnalysis(item({ lifecycle: { stage } })), false);
  const closed = item({ lifecycle: { stage: 'exam_completed' } });
  assert.deepEqual(filterCatalog([closed], '', 'all', 'registration_closed'), [closed]);
  const { LifecycleFilters } = loadTypeScript(path.join(__dirname, '../src/lifecycle-status.tsx'));
  const markup = renderToStaticMarkup(React.createElement(LifecycleFilters, { items: [closed], selected: 'all', onChange() {} }));
  assert.match(markup, /Inscrições encerradas/);
  assert.doesNotMatch(markup, /Prova encerrada/);
});

test('renders schedule interruptions with their source and separates final homologation from validity', () => {
  const { LifecycleBadge, LifecycleDetail } = loadTypeScript(path.join(__dirname, '../src/lifecycle-status.tsx'));
  const lifecycle = { stage: 'published', basis: 'official_opening_notice', as_of: '2026-10-31', registration_opens_at: null,
    registration_closes_at: null, exam_date: null, schedule_interrupted: true,
    interruption_evidence: [{ source_url: 'https://official.example/suspensao', page: 2, passage: 'Cronograma suspenso.' }],
    evidence: { registration_opening: [], registration_deadline: [], exam_schedule: [], exam_completion: [], finalization: [] } };
  const contest = item({ lifecycle });
  const badge = renderToStaticMarkup(React.createElement(LifecycleBadge, { item: contest }));
  assert.match(badge, /Edital publicado/);
  assert.match(badge, /Cronograma interrompido/);
  const interrupted = renderToStaticMarkup(React.createElement(LifecycleDetail, { item: contest }));
  assert.match(interrupted, /A fase atual e as datas exigem revisão/);
  assert.match(interrupted, /href="https:\/\/official.example\/suspensao"/);
  lifecycle.stage = 'finalized';
  lifecycle.basis = 'official_final_homologation';
  lifecycle.schedule_interrupted = false;
  const finalized = renderToStaticMarkup(React.createElement(LifecycleDetail, { item: contest }));
  assert.match(finalized, /A homologação do resultado final não implica o fim da validade do concurso ou das nomeações/);
  assert.doesNotMatch(finalized, /Cronograma interrompido/);
});

test('explains the elapsed exam date without requiring a completion publication', () => {
  const { LifecycleDetail } = loadTypeScript(path.join(__dirname, '../src/lifecycle-status.tsx'));
  const lifecycle = { stage: 'exam_completed', basis: 'elapsed_exam_date', as_of: '2026-10-31', registration_opens_at: null,
    registration_closes_at: null, exam_date: '2026-10-30', unknown_fields: [], exam_completion_unconfirmed: true,
    evidence: { registration_opening: [], registration_deadline: [], exam_schedule: [
      { source_url: 'https://official.example/cronograma', page: 1, passage: 'Prova objetiva: 30/10/2026.' },
    ], exam_completion: [], finalization: [] } };
  const contest = item({ lifecycle });
  const elapsed = renderToStaticMarkup(React.createElement(LifecycleDetail, { item: contest }));
  assert.match(elapsed, /Inscrições encerradas/);
  assert.doesNotMatch(elapsed, /Prova encerrada/);
  assert.match(elapsed, /As datas de prova identificadas no cronograma oficial já passaram/);
  assert.match(elapsed, /30\/10\/2026/);
  assert.match(elapsed, /href="https:\/\/official.example\/cronograma"/);
  assert.doesNotMatch(elapsed, /ainda não foi confirmada|confirma que a prova foi aplicada/);
  lifecycle.basis = 'official_exam_completion';
  const confirmed = renderToStaticMarkup(React.createElement(LifecycleDetail, { item: contest }));
  assert.match(confirmed, /Publicação oficial confirma que a prova foi aplicada/);
});

test('shows all role-specific exam dates without assigning one to the whole contest', () => {
  const { LifecycleDetail } = loadTypeScript(path.join(__dirname, '../src/lifecycle-status.tsx'));
  const lifecycle = { stage: 'exam_completed', basis: 'elapsed_exam_date', as_of: '2026-10-31', registration_opens_at: null,
    registration_closes_at: null, exam_date: null, exam_dates: ['2024-04-28', '2024-06-02'], unknown_fields: [], conflicts: ['exam_schedule'],
    evidence: { registration_opening: [], registration_deadline: [], exam_schedule: [], exam_completion: [], finalization: [] } };
  const markup = renderToStaticMarkup(React.createElement(LifecycleDetail, { item: item({ lifecycle }) }));
  assert.match(markup, /28\/04\/2024 · 02\/06\/2024/);
  assert.match(markup, /consulte os documentos para conferir o cronograma/);
  assert.doesNotMatch(markup, /período de inscrições ainda não foi confirmado/);
});

function loadTypeScript(filename) {
  const code = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exported = {};
  const load = dependency => dependency.startsWith('.') ? loadTypeScript(path.resolve(path.dirname(filename), `${dependency}.ts`)) : require(dependency);
  new Function('require', 'exports', code)(load, exported);
  return exported;
}
