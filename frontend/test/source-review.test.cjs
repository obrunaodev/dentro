const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

function load(filename) {
  const source = fs.readFileSync(filename, 'utf8').replace('import.meta.env.VITE_API_BASE_URL', "''");
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const exported = {};
  const dependency = name => name.startsWith('.') ? load(path.resolve(path.dirname(filename), `${name}.ts`)) : require(name);
  new Function('require', 'exports', code)(dependency, exported);
  return exported;
}

const review = () => load(path.join(__dirname, '../src/source-review.tsx'));
const api = () => load(path.join(__dirname, '../src/api.ts')).api;

test('an acquired banca reader explains its finite scope and archived validation page', () => {
  for (const reason of ['exact_concurso_page_verified', 'exact_concurso_page_structure_or_identity_unconfirmed']) {
    const source = { id: 'fixture', protocol_validation: { status: reason.endsWith('_verified') ? 'sample_validated' : 'blocked',
      reason, samples: [], errors: [], pages: [{ url: 'https://organizer.example.org/contest', archive_key: 'samples/proof' }] } };
    const html = renderToStaticMarkup(React.createElement(review().TechnicalResult, { source }));
    assert.match(html, /Ver página usada na validação/);
    assert.match(html, /samples%2Fproof/);
    assert.doesNotMatch(html, /O resultado exige investigação técnica/);
    assert.match(html, reason.endsWith('_verified') ? /Os arquivos e todo o histórico ainda não foram validados/ : /isso não significa que o concurso não exista/);
  }
});

test('readable navigation is not presented as a validated edital', () => {
  const source = { id: 'fixture', protocol_validation: { status: 'navigation_validated',
    reason: 'institution_contest_navigation_readable', samples: [], errors: [] } };
  const html = renderToStaticMarkup(React.createElement(review().TechnicalResult, { source }));
  assert.match(html, /documentos ainda não validados/);
  assert.match(html, /editais e seus dados ainda precisam ser coletados e validados/);
});

test('admin workspace explains authority confirmation separately from technical work', () => {
  const html = renderToStaticMarkup(React.createElement(review().SourceRegistryReview));
  assert.match(html, /Confirmar publicadores oficiais/);
  assert.match(html, /Decisão administrativa/);
  assert.match(html, /Leitura dos arquivos/);
  assert.match(html, /Atualizar lista/);
  assert.doesNotMatch(html, /Configuração JSON/);
});

test('technical results explain the failure and show sample evidence without shifting engineering to the admin', () => {
  const source = { id: 'fixture', protocol_validation: { status: 'unsupported', reason: 'no_supported_document_links',
    validator_version: 4, samples: [], errors: [] } };
  const html = renderToStaticMarkup(React.createElement(review().TechnicalResult, { source }));
  assert.match(html, /RESPONSABILIDADE DA ENGENHARIA/);
  assert.match(html, /não encontrou links de publicações/);
  assert.match(html, /não precisa editar configurações técnicas/);
  assert.doesNotMatch(html, /leitor anterior|verificação foi agendada/);
});

test('API uses authenticated pagination, revision checks, and explicit authority decisions', async () => {
  const original = global.fetch;
  try {
    const client = api();
    global.fetch = async (url, options) => {
      assert.equal(options.credentials, 'include');
      if (url.startsWith('/api/admin/registry?')) {
        const params = new URL(url, 'https://app.example.org').searchParams;
        assert.equal(params.get('after'), 'cursor'); assert.equal(params.get('q'), 'city');
        return { ok: true, status: 200, json: async () => ({ items: [], summary: [], next_cursor: null }) };
      }
      assert.equal(url, '/api/admin/registry/source%2Fid/decision');
      assert.equal(options.method, 'POST');
      const body = JSON.parse(options.body);
      assert.equal(body.expected_revision, 7); assert.equal(body.action, 'approve');
      assert.equal(body.identity_confirmed, true);
      return { ok: true, status: 200, json: async () => ({ id: 'source/id', authority_status: 'approved', definition: null }) };
    };
    await client.registryPage('pending', 'all', 'cursor', 'city');
    const result = await client.decideSource('source/id', { expected_revision: 7, action: 'approve', note: 'Checked evidence', identity_confirmed: true });
    assert.equal(result.definition, null);
    assert.match(client.sourceEvidenceUrl('source/id', 'proof/file'), /source%2Fid\/evidence\?key=proof%2Ffile/);
  } finally { global.fetch = original; }
});

test('automatic repair explains an unsuccessful replacement without presenting it as ready', () => {
  const source = { id: 'fixture', automatic_repair: { status: 'replacement_not_readable', model: 'local-model',
    checked_at: 1, candidates: [], pages: [], decision: { reason: 'O canal ainda exige configuração de consulta.' } } };
  const html = renderToStaticMarkup(React.createElement(review().TechnicalResult, { source }));
  assert.match(html, /Correção automática/);
  assert.match(html, /continua fora da coleta/);
  assert.match(html, /exige configuração de consulta/);
});

test('agent failures expose their concrete reason without claiming a working reader', () => {
  const source = { id: 'fixture', automatic_repair: { status: 'failed', model: 'local-model', checked_at: 1,
    candidates: [], pages: [], errors: [{ type: 'ValueError', message: 'Source agent returned an incomplete response' }] } };
  const html = renderToStaticMarkup(React.createElement(review().TechnicalResult, { source }));
  assert.match(html, /Falha na investigação/);
  assert.match(html, /incomplete response/);
  assert.match(html, /continua fora da coleta/);
});

test('a working reader is not described as excluded by an older repair failure', () => {
  const source = { id: 'fixture', collector_ready: true, automatic_repair: { status: 'no_verified_replacement',
    model: 'local-model', checked_at: 1, candidates: [], pages: [] } };
  const html = renderToStaticMarkup(React.createElement(review().TechnicalResult, { source }));
  assert.match(html, /já possui um leitor validado/);
  assert.doesNotMatch(html, /continua fora da coleta/);
});
