const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
function load(name) {
  const source = fs.readFileSync(path.join(__dirname, '../src', name), 'utf8').replace('import.meta.env.VITE_API_BASE_URL', "''");
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const exports = {};
  new Function('require', 'exports', code)(name => name.startsWith('./') ? load(`${name.slice(2)}${name === './api' || name === './regions' ? '.ts' : '.tsx'}`) : require(name), exports);
  return exports;
}
function fixture() {
  return { selected_sources: 1, configured_sources: 2, national_coverage_verified: false, completeness_basis: 'Explicit receipts only',
    sources: [{ source_id: 'source', label: 'Fonte oficial', channel_id: 'channel', route_mode: 'v2', reader: { revision: 1, state: 'enumeration_ready', current: 1 }, last_successful_listing_check: null,
      listing: [{ lane: 'recent', state: 'ready', desired_generation: 1, applied_generation: 0, checked_at: null, reason: null, window: { from_date: '2026-01-01', to_date: '2026-11-05' } }], coverage: [], gazette_indexing: { by_state: {}, basis: 'Current revision' } }],
    gazette_indexing: { total: 0, by_state: {} }, discovery_records: { total: 7, by_kind: { contest: 7 }, by_outcome: { admitted: 7 } }, workspaces: { total: 2 },
    resources: { associations: 3, distinct_files: 2, downloaded_files: 1, processing_pending: 2, refresh_pending: 0, by_state: { ready: 2 }, file_count_basis: 'Distinct keys' },
    catalog_publication: { desired_generations: 3, applied_generations: 2, pending_workspaces: 1, last_published_at: null, timestamp_scope: 'Shared catalog', generation_basis: 'Projection requests' } };
}
async function coverage(value) {
  const saved = global.fetch;
  global.fetch = async () => ({ ok: true, status: 200, json: async () => value });
  try { return await load('api.ts').api.coverage(); } finally { global.fetch = saved; }
}
test('accepts additive coverage and preserves legacy-only response', async () => {
  assert.deepEqual(await coverage({ ingestion_v2: fixture(), unique_documents: 0 }), { ingestion_v2: fixture(), unique_documents: 0 });
  assert.deepEqual(await coverage({ unique_documents: 0 }), { unique_documents: 0 });
});
test('rejects malformed counters, receipts and unsupported completeness claims', async () => {
  for (const change of [v => v.resources.downloaded_files = -1, v => v.selected_sources = 2,
    v => v.national_coverage_verified = true, v => v.sources[0].reader.current = true,
    v => v.sources[0].coverage = [null], v => v.sources[0].listing[0].checked_at = 'today',
    v => v.catalog_publication.last_published_at = 'invalid', v => v.discovery_records.by_kind.contest = 1.5,
    v => v.sources[0].gazette_indexing.by_state = [], v => v.sources[0].gazette_indexing.awaiting_index = -1,
    v => v.sources[0].gazette_indexing.unaccepted_pages = -1,
    v => v.sources[0].gazette_indexing.replay_blocked = { gazette_replay_group_over_limit: -1 }]) {
    const value = fixture(); change(value);
    await assert.rejects(coverage({ ingestion_v2: value }), /Resumo da ingestão inválido/);
  }
});
test('shows actual scoped counts and missing receipts without claiming completeness', () => {
  const { IngestionCoverage } = load('ingestion-coverage.tsx');
  const html = renderToStaticMarkup(React.createElement(IngestionCoverage, { coverage: fixture() }));
  assert.match(html, /<strong>7<\/strong><span>REGISTROS ENCONTRADOS NAS FONTES/);
  assert.match(html, /Arquivos distintos identificados: 2/);
  assert.match(html, /2026-01-01 a 2026-11-05/);
  assert.match(html, /Conclusão da enumeração ainda não comprovada/);
  assert.match(html, /não comprovam leitura integral dos PDFs/);
  assert.match(html, /ainda não registrada/);
  assert.doesNotMatch(html, /100%|todos os concursos encontrados/i);
});

test('shows editions still awaiting acquisition or indexing', () => {
  const value = fixture();
  value.sources[0].gazette_indexing.awaiting_index = 1;
  value.sources[0].gazette_indexing.unaccepted_pages = 2;
  const { IngestionCoverage } = load('ingestion-coverage.tsx');
  const html = renderToStaticMarkup(React.createElement(IngestionCoverage, { coverage: value }));
  assert.match(html, /Edições encontradas aguardando download ou início da indexação: 1/);
  assert.match(html, /Páginas dos diários ainda não validadas: 2/);
});

test('explains why an edition cannot yet be reprocessed', () => {
  const value = fixture();
  value.sources[0].gazette_indexing.replay_blocked = {
    gazette_replay_group_over_limit: 2,
    gazette_replay_peer_not_ready: 1,
  };
  const { IngestionCoverage } = load('ingestion-coverage.tsx');
  const html = renderToStaticMarkup(React.createElement(IngestionCoverage, { coverage: value }));
  assert.match(html, /quantidade de índices relacionados: 2/);
  assert.match(html, /equipe técnica precisa ampliar o suporte/);
  assert.match(html, /aguardando a validação dos índices relacionados: 1/);
});
test('separates old metrics in a closed disclosure when current sources exist', () => {
  const source = fs.readFileSync(path.join(__dirname, '../src/collection-coverage.tsx'), 'utf8');
  assert.match(source, /<IngestionCoverage coverage=\{coverage.ingestion_v2\}/);
  assert.match(source, /<details open=\{!\(coverage.ingestion_v2 && coverage.ingestion_v2.selected_sources > 0\)\}/);
  const main = fs.readFileSync(path.join(__dirname, '../src/main.tsx'), 'utf8');
  assert.match(main, /key=\{`coverage:/); assert.match(main, /key=\{`discoveries:/);
});

test('accepts actual backend coverage with ISO listing checks and numeric publication timestamp', async () => {
  const actual = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures/ingestion-v2-coverage.json'), 'utf8'));
  assert.deepEqual(await coverage(actual), actual);
  const { IngestionCoverage } = load('ingestion-coverage.tsx');
  const html = renderToStaticMarkup(React.createElement(IngestionCoverage, { coverage: actual.ingestion_v2 }));
  assert.match(html, /Enumeração das publicações: Etapa concluída no período consultado/);
  assert.doesNotMatch(html, /Invalid Date/);
});

test('separates active preliminary excluded and undecided workspaces', async () => {
  const value = fixture();
  value.workspaces = { total: 4, by_decision: { active: 1, preliminary: 1, excluded: 1, unclassified: 1 } };
  await coverage({ ingestion_v2: value });
  const { IngestionCoverage } = load('ingestion-coverage.tsx');
  const html = renderToStaticMarkup(React.createElement(IngestionCoverage, { coverage: value }));
  assert.match(html, /Ativos segundo as evidências: 1/);
  assert.match(html, /Em verificação: 1/);
  assert.match(html, /Excluídos pelas regras de seleção: 1/);
  assert.match(html, /Ainda sem decisão: 1/);
  value.workspaces.by_decision.active = 2;
  await assert.rejects(coverage({ ingestion_v2: value }), /Resumo da ingestão inválido/);
});

test('explains supported reader failures without exposing machine states', () => {
  const { IngestionCoverage } = load('ingestion-coverage.tsx');
  for (const [state, explanation] of [
    ['navigation_only', 'Somente navegação; enumeração ainda não comprovada'],
    ['broken', 'Leitor com falha; exige investigação técnica'],
    ['unsupported', 'Formato da fonte sem suporte; exige adaptação técnica'],
  ]) {
    const value = fixture(); value.sources[0].reader.state = state;
    const html = renderToStaticMarkup(React.createElement(IngestionCoverage, { coverage: value }));
    assert.ok(html.includes(explanation));
    assert.ok(!html.includes(`Estado registrado: ${state}`));
  }
});

test('distinguishes coverage stages, successful checks and recent versus historical queries', () => {
  const actual = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures/ingestion-v2-coverage.json'), 'utf8')).ingestion_v2;
  actual.sources[0].coverage.push({ ...actual.sources[0].coverage[0], stage: 'edition_indexing' });
  actual.sources[0].coverage.push({ ...actual.sources[0].coverage[0], stage: 'candidate_processing', state: 'complete' });
  const { IngestionCoverage } = load('ingestion-coverage.tsx');
  const html = renderToStaticMarkup(React.createElement(IngestionCoverage, { coverage: actual }));
  assert.match(html, /Última consulta bem-sucedida/);
  assert.match(html, /Consulta recente/); assert.match(html, /Consulta histórica/);
  assert.match(html, /Indexação das edições: Etapa concluída no período consultado/);
  assert.match(html, /Processamento dos candidatos: Etapa concluída/);
});


test('shows the retained publication when new catalog verification is pending', () => {
  const { CatalogPublicationStatus } = load('collection-coverage.tsx');
  const html = renderToStaticMarkup(React.createElement(CatalogPublicationStatus, { pending: true }));
  assert.match(html, /role="status"/);
  assert.match(html, /Atualização do catálogo pendente/);
  assert.match(html, /vendo a última publicação/);
  assert.match(html, /temporariamente ocultos durante a revalidação/);
  assert.doesNotMatch(html, /coleta concluída|está processando|em poucos minutos/);
  for (const pending of [false, undefined]) {
    assert.equal(renderToStaticMarkup(React.createElement(CatalogPublicationStatus, { pending })), '');
  }
});
