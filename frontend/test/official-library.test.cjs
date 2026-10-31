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
