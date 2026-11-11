const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const filename = path.join(__dirname, '../src/document-validation-progress.tsx');
const code = ts.transpileModule(fs.readFileSync(filename, 'utf8'), { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021, jsx: ts.JsxEmit.ReactJSX,
} }).outputText;
const exported = {};
new Function('require', 'exports', code)(require, exported);

test('renders every validation state with counts and no claim of complete extraction', () => {
  const states = { extraction_pending: 'aguardando leitura', validation_pending: 'conferência ainda não terminou',
    validation_unresolved: 'não conseguiu confirmar', validation_rejected: 'não são usados como evidência',
    boundary_unresolved: 'texto está indisponível', projection_pending: 'dados do concurso ainda', complete: 'Todas as páginas deste vínculo' };
  for (const [state, reason] of Object.entries(states)) {
    const markup = renderToStaticMarkup(React.createElement(exported.DocumentValidationProgress, {
      progress: { state, queue_state: 'idle', scheduled_retry_at: null, accepted_pages: 2, total_pages: 5, rejected_pages: 1, unresolved_pages: 1, pending_pages: 1, rejected_page_numbers: [7], unresolved_page_numbers: [8], checked_at: null },
    }));
    assert.ok(markup.includes(reason), state);
    assert.match(markup, /2\/5 páginas validadas · 1 rejeitadas · 1 inconclusivas · 1 pendentes/);
    assert.doesNotMatch(markup, /Última conferência/);
    assert.match(markup, /Páginas rejeitadas: 7/);
    assert.match(markup, /Páginas inconclusivas: 8/);
  }
});

test('renders the recorded check time only when supplied', () => {
  const markup = renderToStaticMarkup(React.createElement(exported.DocumentValidationProgress, {
    progress: { state: 'complete', queue_state: 'idle', scheduled_retry_at: null, accepted_pages: 1, total_pages: 1, rejected_pages: 0, unresolved_pages: 0, pending_pages: 0, rejected_page_numbers: [], unresolved_page_numbers: [], checked_at: 1794427200 },
  }));
  assert.match(markup, /Última conferência:/);
});

test('announces retries only from a recorded schedule', () => {
  const progress = { state: 'validation_rejected', accepted_pages: 0, total_pages: 1, rejected_pages: 1,
    unresolved_pages: 0, pending_pages: 0, rejected_page_numbers: [1], unresolved_page_numbers: [], checked_at: null,
    queue_state: 'dead', scheduled_retry_at: null };
  let markup = renderToStaticMarkup(React.createElement(exported.DocumentValidationProgress, { progress }));
  assert.match(markup, /Sem nova tentativa/);
  assert.doesNotMatch(markup, /Nova tentativa agendada:/);
  progress.queue_state = 'queued'; progress.scheduled_retry_at = 2000000000;
  markup = renderToStaticMarkup(React.createElement(exported.DocumentValidationProgress, { progress }));
  assert.match(markup, /Nova tentativa agendada:/);
});
