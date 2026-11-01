const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

const code = ts.transpileModule(fs.readFileSync(path.join(__dirname, '../src/answer-evidence.tsx'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
const exported = {};
new Function('require', 'exports', code)(require, exported);

test('shows cited passage wording and its original page without rendering embedded markup', () => {
  const answer = { answer: 'Resposta', citations: [], unsupported_citations: false,
    evidence: [{ title: 'Edital', document_id: 'notice', page: 2, text_sha256: 'digest', text: 'Vencimento: R$ 8.000,00. <script>texto</script>' }] };
  const html = renderToStaticMarkup(React.createElement(exported.AnswerEvidence, { answer }));
  assert.match(html, /Conferir trechos citados/);
  assert.match(html, /Edital · página 2/);
  assert.match(html, /R\$ 8.000,00/);
  assert.match(html, /&lt;script&gt;/);
  assert.doesNotMatch(html, /<script>/);
});

test('does not invent evidence when an older response has none', () => {
  const answer = { answer: 'Resposta', citations: [], unsupported_citations: false };
  assert.equal(renderToStaticMarkup(React.createElement(exported.AnswerEvidence, { answer })), '');
});
