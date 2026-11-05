const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

function loadTypeScript(filename) {
  const source = fs.readFileSync(filename, 'utf8').replace('import.meta.env.VITE_API_BASE_URL', "''");
  const code = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exported = {};
  const load = dependency => dependency.startsWith('.') ? loadTypeScript(path.resolve(path.dirname(filename), `${dependency}.ts`)) : require(dependency);
  new Function('require', 'exports', code)(load, exported);
  return exported;
}

test('discloses a partial assistant library without claiming full coverage', () => {
  const { OfficialLibraryLimitNotice } = loadTypeScript(path.join(__dirname, '../src/official-library.tsx'));
  const markup = renderToStaticMarkup(React.createElement(OfficialLibraryLimitNotice, { partial: true }));
  assert.match(markup, /Consulta parcial ao acervo/);
  assert.match(markup, /trechos validados carregados/);
  assert.equal(renderToStaticMarkup(React.createElement(OfficialLibraryLimitNotice, { partial: false })), '');
});

test('keeps historical collection disabled until followed contests have loaded', () => {
  const { OfficialLibrary } = loadTypeScript(path.join(__dirname, '../src/official-library.tsx'));
  const markup = renderToStaticMarkup(React.createElement(OfficialLibrary, { opportunityId: 'a/b', allowHistory: true }));
  assert.match(markup, /<button[^>]*disabled=""[^>]*>Acompanhar concurso<\/button>/);
  assert.match(markup, /<button[^>]*disabled=""[^>]*>Buscar provas anteriores e similares/);
  assert.match(markup, /Consultando concursos acompanhados/);
});

test('keeps public official documents available without private follow controls', () => {
  const { OfficialLibrary } = loadTypeScript(path.join(__dirname, '../src/official-library.tsx'));
  const markup = renderToStaticMarkup(React.createElement(OfficialLibrary, { opportunityId: 'a/b' }));
  assert.match(markup, /PUBLICAÇÕES EM ORDEM CRONOLÓGICA/);
  assert.doesNotMatch(markup, /Acompanhar concurso|Buscar provas anteriores e similares|Consultando concursos acompanhados/);
});

test('distinguishes partial extraction from a document requiring recovery', () => {
  const { OfficialDocumentCoverage } = loadTypeScript(path.join(__dirname, '../src/official-library.tsx'));
  const document = { extracted_pages: 2, processing_coverage: { status: 'partial', accepted_pages: 2, total_pages: 10 } };
  let markup = renderToStaticMarkup(React.createElement(OfficialDocumentCoverage, { document }));
  assert.match(markup, /2\/10 páginas validadas/);
  assert.match(markup, /restante em processamento/);
  document.processing_coverage.status = 'quarantined';
  markup = renderToStaticMarkup(React.createElement(OfficialDocumentCoverage, { document }));
  assert.match(markup, /recuperação pendente/);
  assert.doesNotMatch(markup, /restante em processamento/);
});

test('published partial notices disclose that essential evidence is ready but extraction is incomplete', () => {
  const { ContestEvidence } = loadTypeScript(path.join(__dirname, '../src/contest-evidence.tsx'));
  const item = { details: { notice_url: 'https://official.example/notice.pdf',
    processing_coverage: { status: 'partial', accepted_pages: 3, total_pages: 20 } } };
  const markup = renderToStaticMarkup(React.createElement(ContestEvidence, { item }));
  assert.match(markup, /Dados essenciais verificados/);
  assert.match(markup, /3\/20 páginas/);
});
