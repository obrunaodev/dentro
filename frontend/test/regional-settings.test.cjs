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
  const load = dependency => {
    if (!dependency.startsWith('.')) return require(dependency);
    const target = path.resolve(path.dirname(filename), dependency);
    return loadTypeScript(fs.existsSync(`${target}.ts`) ? `${target}.ts` : `${target}.tsx`);
  };
  new Function('require', 'exports', code)(load, exported);
  return exported;
}

test('separates uncertain document links from verified concurso documents', () => {
  const { UnresolvedDocumentLinks } = loadTypeScript(path.join(__dirname, '../src/discoveries.tsx'));
  const markup = renderToStaticMarkup(React.createElement(UnresolvedDocumentLinks, { documents: {
    total: 2, items: [{ url: 'https://official.example/arquivo.pdf', title: 'Arquivo de concursos', reason: 'other_contests_section' }],
  } }));
  assert.match(markup, /Arquivos com vínculo não confirmado · 2/);
  assert.match(markup, /não autoriza coleta nem uso como evidência/);
  assert.match(markup, /seção de outros concursos/);
  assert.match(markup, /primeiros 1 links de 2/);
  assert.equal(renderToStaticMarkup(React.createElement(UnresolvedDocumentLinks, { documents: { total: 0, items: [] } })), '');
});

test('explains quarantine, separate vision waits, and automatic storage backpressure', () => {
  const { DocumentProcessingNotices } = loadTypeScript(path.join(__dirname, '../src/collection-coverage.tsx'));
  const extraction = { statuses: [], failed_jobs: 0,
    pipeline: [{ state: 'quarantined', documents: 3 }, { state: 'waiting_vision', documents: 2 }],
    download_pressure: { paused: true } };
  const markup = renderToStaticMarkup(React.createElement(DocumentProcessingNotices, { extraction }));
  assert.match(markup, /3 arquivos preservados para investigação/);
  assert.match(markup, /não são publicados como leitura concluída/);
  assert.match(markup, /Aguardando leitura visual: 2 documentos/);
  assert.match(markup, /Downloads de documentos pausados/);
  assert.match(markup, /busca de publicações e metadados continua independentemente da fila de PDFs/);
  assert.equal(renderToStaticMarkup(React.createElement(DocumentProcessingNotices,
    { extraction: { statuses: [], failed_jobs: 0 } })), '');
});

test('explains blocked ingestion sources without asking users to fix crawler infrastructure', () => {
  const { IngestionBlocks } = loadTypeScript(path.join(__dirname, '../src/regional-settings.tsx'));
  const blocks = [{ source_id: 'one', label: 'Diário oficial', url: 'https://official.example/journal',
    category: 'reader', checked_at: 100 }];
  const markup = renderToStaticMarkup(React.createElement(IngestionBlocks, { blocks }));
  assert.match(markup, /Fontes sem coleta ativa · 1/);
  assert.match(markup, /Diário oficial/);
  assert.match(markup, /O leitor desta fonte ainda não está pronto/);
  assert.match(markup, /ainda não contam como pesquisadas/);
  assert.equal(renderToStaticMarkup(React.createElement(IngestionBlocks, { blocks: [] })), '');
});

test('labels a preliminary concurso whose institution is unknown', () => {
  const { DiscoveryInstitution } = loadTypeScript(path.join(__dirname, '../src/discoveries.tsx'));
  const markup = renderToStaticMarkup(React.createElement(DiscoveryInstitution,
    { item: { institution: null, institution_unconfirmed: true } }));
  assert.match(markup, /Órgão não identificado/);
  assert.match(markup, /órgão responsável ainda em verificação/);
});

test('offers preliminary contest chat without starting the assistant during rendering', () => {
  const { DiscoveryChat } = loadTypeScript(path.join(__dirname, '../src/discoveries.tsx'));
  const markup = renderToStaticMarkup(React.createElement(DiscoveryChat, { workspaceId: 'candidate' }));
  assert.match(markup, /Conversar sobre este concurso/);
  assert.match(markup, /texto oficial verificado disponível/);
  assert.match(markup, /Verificando assistente/);
});

test('explains retained inspection and file-refresh gaps', () => {
  const { IngestionIssues } = loadTypeScript(path.join(__dirname, '../src/regional-settings.tsx'));
  const issues = { inspections: { total: 1, items: [{ source_id: 'one', source_label: 'Diário',
    title: 'Publicação', url: 'https://official.example/notice', reason: 'inspection_identity_ambiguous' }] },
    file_refreshes: { total: 1, items: [{ source_id: 'one', source_label: 'Diário',
      url: 'https://official.example/file.pdf', reason: 'current_permission_unavailable' }] } };
  const markup = renderToStaticMarkup(React.createElement(IngestionIssues, { issues }));
  assert.match(markup, /Registros e arquivos com leitura incompleta · 2/);
  assert.match(markup, /não identifica um único concurso e edital/);
  assert.match(markup, /Não há comprovação atual para consultar este arquivo/);
  assert.match(markup, /precisam de correção técnica/);
  assert.match(markup, /<strong>Publicação<\/strong>/);
  assert.match(markup, /<strong>Arquivo oficial<\/strong>/);
});

const state = (code, cities = []) => ({ code, name: code, cities });
const city = id => ({ id, name: `Cidade ${id}` });
const research = { branches: ['legislative', 'judiciary'], search_terms: ['expressão de busca'], role_terms: ['cargo escolhido'] };

test('bounds geography to three distinct states and three cities in each state', () => {
  const { regionalError } = loadTypeScript(path.join(__dirname, '../src/regions.ts'));
  const valid = { scopes: ['federal', 'state', 'municipal'], states: [state('MG', [city('3106200'), city('3170206'), city('3136702')]), state('DF'), state('SP')] };
  assert.equal(regionalError(valid), '');
  assert.match(regionalError({ ...valid, states: [...valid.states, state('RJ')] }), /máximo 3 estados/);
  assert.match(regionalError({ ...valid, states: [state('MG', [...valid.states[0].cities, city('3118601')])] }), /máximo 3 cidades por estado/);
  assert.match(regionalError({ ...valid, states: [state('MG'), state('MG')] }), /Cada estado/);
  assert.match(regionalError({ ...valid, states: [state('MG', [city('3106200'), city('3106200')])] }), /Cada cidade/);
  assert.match(regionalError({ ...valid, states: [state('MG')] }), /ao menos uma cidade/);
  assert.equal(regionalError({ scopes: ['federal'], states: [state('DF')] }), '');
  assert.match(regionalError({ scopes: [], states: [] }), /ao menos uma esfera/);
});

test('renders saved account geography and an explicit crawler refresh action', () => {
  const { RegionalSettings } = loadTypeScript(path.join(__dirname, '../src/regional-settings.tsx'));
  const value = { ...research, scopes: ['state', 'municipal'], states: [state('RS', [city('4314902')])], configured: true, updated_at: '2026-10-31T12:00:00Z' };
  const markup = renderToStaticMarkup(React.createElement(RegionalSettings, { value, onSaved() {} }));
  assert.match(markup, /Estadual · Municipal \/ RS/);
  assert.match(markup, /Buscar atualizações/);
  assert.match(markup, /Alterar pesquisa/);
  assert.match(markup, /Legislativo · Judiciário/);
  assert.doesNotMatch(markup, /Termos para buscar|Cargos ou áreas de interesse|FONTES OFICIAIS · INVENTÁRIO COMPARTILHADO/);
  assert.doesNotMatch(markup, /Federal · MG · BH|Belo Horizonte/);
});

test('requires only powers and geography while the server supplies IT vocabulary', () => {
  const { researchError, researchTerms } = loadTypeScript(path.join(__dirname, '../src/regions.ts'));
  const value = { ...research, scopes: ['federal'], states: [state('RS')], configured: true, updated_at: null };
  assert.equal(researchError(value), '');
  assert.match(researchError({ ...value, branches: [] }), /ao menos um poder/);
  assert.equal(researchError({ ...value, search_terms: [] }), '');
  assert.equal(researchError({ ...value, role_terms: [] }), '');
  assert.deepEqual(researchTerms(' cargo escolhido \n\n cargo escolhido\nOutra área '), ['cargo escolhido', 'Outra área']);
  const { RegionalSettings } = loadTypeScript(path.join(__dirname, '../src/regional-settings.tsx'));
  const markup = renderToStaticMarkup(React.createElement(RegionalSettings, { value: { ...value, scopes: [], states: [], configured: false, branches: [], search_terms: [], role_terms: [] }, onSaved() {} }));
  assert.match(markup, /Executivo/);
  assert.match(markup, /Legislativo/);
  assert.match(markup, /Judiciário/);
  assert.match(markup, /Órgãos autônomos/);
  assert.doesNotMatch(markup, /Termos para buscar publicações|Usar termos de TI/);
  assert.match(markup, /vocabulário de cargos de TI automaticamente/);
  assert.doesNotMatch(markup, /checked=""/);
});

test('builds source definitions from account research and preserves declarative protocol configuration', () => {
  const { sourceFromForm } = loadTypeScript(path.join(__dirname, '../src/research-sources.tsx'));
  const preferences = { ...research, scopes: ['municipal'], states: [state('RS', [city('4314902')])], configured: true, updated_at: null };
  const config = { items_path: 'response.publications', fields: { title: 'heading', url: 'document' }, pagination: { parameter: 'cursor', start: 1 }, backfill: true };
  const form = new FormData();
  Object.entries({ label: 'Fonte escolhida', url: 'https://publisher.example/publications', jurisdiction: 'municipal', branch: 'judiciary', role: 'gazette',
    adapter: 'json', state: 'RS', municipality_id: '4314902', path_prefix: '/publications', config: JSON.stringify(config), enabled: 'on' }).forEach(([key, value]) => form.set(key, value));
  const source = sourceFromForm(form, preferences, '');
  assert.deepEqual(source, { id: '', label: 'Fonte escolhida', url: 'https://publisher.example/publications', jurisdiction: 'municipal', branch: 'judiciary', role: 'gazette', adapter: 'json',
    geography: { jurisdiction: 'municipal', state: 'RS', municipality_id: '4314902' }, allowed_hosts: ['publisher.example'], path_prefix: '/publications', config, enabled: true });
  form.set('adapter', 'form');
  assert.equal(sourceFromForm(form, preferences, '').adapter, 'form');
  form.set('adapter', 'json');
  form.set('allowed_hosts', 'publisher.example\ndocuments.example');
  form.delete('enabled');
  assert.deepEqual(sourceFromForm(form, preferences, 'saved-id').allowed_hosts, ['publisher.example', 'documents.example']);
  assert.equal(sourceFromForm(form, preferences, 'saved-id').enabled, false);
  assert.throws(() => sourceFromForm(form, { ...preferences, states: [state('SC', [city('4205407')])] }, ''), /estado salvo/);
  form.set('municipality_id', '4205407');
  assert.throws(() => sourceFromForm(form, preferences, ''), /cidade salva/);
  form.set('municipality_id', '4314902'); form.set('branch', 'executive');
  assert.throws(() => sourceFromForm(form, preferences, ''), /poder salvo/);
  form.set('branch', 'judiciary'); form.set('config', '[]');
  assert.throws(() => sourceFromForm(form, preferences, ''), /objeto JSON/);
  form.set('config', '{}'); form.set('url', 'javascript:alert(1)');
  assert.throws(() => sourceFromForm(form, preferences, ''), /endereço público/);
  form.set('url', 'http://publisher.example/publications');
  assert.throws(() => sourceFromForm(form, preferences, ''), /HTTPS/);
});

test('keeps official chat available without offering profile context for closed contests', () => {
  const { ProfileContext } = loadTypeScript(path.join(__dirname, '../src/profile-context.tsx'));
  const markup = renderToStaticMarkup(React.createElement(ProfileContext, { allowed: false, checked: true, onChange() {} }));
  assert.match(markup, /documentos e dados oficiais, sem análise do seu perfil/);
  assert.doesNotMatch(markup, /checkbox|Incluir meu perfil/);
  const allowed = renderToStaticMarkup(React.createElement(ProfileContext, { allowed: true, checked: true, onChange() {} }));
  assert.match(allowed, /type="checkbox" checked=""/);
});

test('explains why an unlinked organizer waits and how the system resumes it', () => {
  const { IngestionIssues } = loadTypeScript(path.join(__dirname, '../src/regional-settings.tsx'));
  const issues = { inspections: { total: 1, items: [{ source_id: 'organizer', source_label: 'Banca',
    title: 'Concurso', url: 'https://organizer.example/contest', reason: 'organizer_contest_relationship_unconfirmed' }] },
    file_refreshes: { total: 0, items: [] } };
  const markup = renderToStaticMarkup(React.createElement(IngestionIssues, { issues }));
  assert.match(markup, /publicação oficial do órgão/);
  assert.match(markup, /retoma a inspeção automaticamente/);
  assert.doesNotMatch(markup, /organizer_contest_relationship_unconfirmed|suporte técnico adicional/);
});

test('refreshes catalog data only when a known published revision changes', () => {
  const { catalogRevisionChanged } = loadTypeScript(path.join(__dirname, '../src/collection-coverage.tsx'));
  assert.equal(catalogRevisionChanged(undefined, 'revision-1'), false);
  assert.equal(catalogRevisionChanged('revision-1', 'revision-1'), false);
  assert.equal(catalogRevisionChanged('revision-1', undefined), false);
  assert.equal(catalogRevisionChanged(null, null), false);
  assert.equal(catalogRevisionChanged(null, 'revision-1'), true);
  assert.equal(catalogRevisionChanged('revision-1', 'revision-2'), true);
});

test('describes missing coverage for each selected power using saved geographic identities', () => {
  const { missingSourceLabel } = loadTypeScript(path.join(__dirname, '../src/collection-coverage.tsx'));
  const preferences = { states: [{ code: 'SC', name: 'Santa Catarina', cities: [{ id: '4205407', name: 'Florianópolis' }] }] };
  assert.equal(missingSourceLabel('missing:federal:judiciary', preferences), 'Federal · Judiciário');
  assert.equal(missingSourceLabel('missing:state:executive:SC', preferences), 'Estadual · Executivo · Santa Catarina');
  assert.equal(missingSourceLabel('missing:municipal:legislative:SC:4205407', preferences), 'Municipal · Legislativo · Santa Catarina · Florianópolis');
  assert.equal(missingSourceLabel('missing:state:independent:PR', preferences), 'Estadual · Órgãos autônomos · PR');
});

test('labels declared judiciary and legislative powers and marks unknown catalog powers explicitly', () => {
  const { GovernmentBranchLabel } = loadTypeScript(path.join(__dirname, '../src/government-branch.tsx'));
  for (const [branch, label] of [['executive', 'Executivo'], ['judiciary', 'Judiciário'], ['legislative', 'Legislativo'], ['independent', 'Órgãos autônomos']]) {
    const markup = renderToStaticMarkup(React.createElement(GovernmentBranchLabel, { item: { details: { branch } } }));
    assert.match(markup, new RegExp(label));
    assert.doesNotMatch(markup, /a confirmar/);
  }
  const uncertain = renderToStaticMarkup(React.createElement(GovernmentBranchLabel, { item: { branch_unconfirmed: true } }));
  assert.match(uncertain, /Poder a confirmar/);
});

test('renders geography-only authorizations without inventing edital evidence or crashing on absent roles', () => {
  const { ContestEvidence } = loadTypeScript(path.join(__dirname, '../src/contest-evidence.tsx'));
  const authorization = { status: 'authorized', details: { geography: { jurisdiction: 'federal' } } };
  assert.equal(renderToStaticMarkup(React.createElement(ContestEvidence, { item: authorization })), '');
  const notice = { details: { notice_id: '1/2026', notice_url: 'https://official.example/edital.pdf', banca: null,
    it_roles: [{ title: 'Analista de TI', source_url: 'https://official.example/edital.pdf', page: 2 }],
    diary_origin: { act_url: 'https://official.example/diario/ato', page: 1 } } };
  const markup = renderToStaticMarkup(React.createElement(ContestEvidence, { item: notice }));
  assert.match(markup, /Edital 1\/2026/);
  assert.match(markup, /Analista de TI/);
  assert.match(markup, /href="https:\/\/official.example\/diario\/ato"/);
  assert.match(markup, /Conferir no edital/);
});

test('explains archived-original failures as engineering work while other records continue', () => {
  const { IngestionIssues } = loadTypeScript(path.join(__dirname, '../src/regional-settings.tsx'));
  const issues = { inspections: { total: 0, items: [] }, file_refreshes: { total: 0, items: [] },
    container_refreshes: { total: 21, items: [{ source_id: 'institution', source_label: 'Órgão oficial',
      title: 'Concurso público · Edital 1/2026', url: 'https://official.example/concurso',
      reason: 'archive_missing_or_corrupt', checked_at: 1793900000 }] } };
  const markup = renderToStaticMarkup(React.createElement(IngestionIssues, { issues }));
  assert.match(markup, /Registros e arquivos com leitura incompleta · 21/);
  assert.match(markup, /arquivo original arquivado está ausente ou corrompido/);
  assert.match(markup, /equipe de engenharia precisa recuperar ou corrigir/);
  assert.match(markup, /outros registros continuam sendo processados/);
  assert.match(markup, /registros de origem e os motivos dessas pendências foram mantidos/);
  assert.match(markup, /Última verificação:/);
  assert.match(markup, /Mostrando até 20 exemplos de cada tipo/);
  assert.match(markup, /href="https:\/\/official.example\/concurso"/);
  assert.doesNotMatch(markup, /archive_missing_or_corrupt|\/tmp\/|aprovar fonte|revisão manual|As evidências foram preservadas/i);
  assert.equal(renderToStaticMarkup(React.createElement(IngestionIssues, {
    issues: { inspections: { total: 0, items: [] }, file_refreshes: { total: 0, items: [] } },
  })), '');
});

async function readResearchStatus(payload) {
  const original = global.fetch;
  global.fetch = async () => ({ status: 200, ok: true, json: async () => payload });
  try {
    const { api } = loadTypeScript(path.join(__dirname, '../src/api.ts'));
    return await api.researchStatus();
  } finally { global.fetch = original; }
}

test('accepts bounded archive issues and older research-status responses', async () => {
  const previous = { state: 'succeeded', source_count: 1, pending_sources: 0, unreadable_sources: 0,
    last_error: null, updated_at: 1793900000, ingestion_issues: {
      inspections: { total: 0, items: [] }, file_refreshes: { total: 0, items: [] } } };
  assert.deepEqual(await readResearchStatus(previous), previous);
  const current = structuredClone(previous);
  current.ingestion_issues.container_refreshes = { total: 1, items: [{ source_id: 'official', source_label: 'Fonte',
    title: 'Concurso', url: 'https://official.example/concurso', reason: 'archive_missing_or_corrupt', checked_at: 1793900000 }] };
  assert.deepEqual(await readResearchStatus(current), current);
});

test('rejects malformed archive issue counts, transport URLs and internal paths', async () => {
  const entry = { source_id: 'official', source_label: 'Fonte', title: 'Concurso',
    url: 'https://official.example/concurso', reason: 'archive_missing_or_corrupt', checked_at: 1793900000 };
  const invalid = [null, { total: -1, items: [] }, { total: 0, items: [entry] },
    { total: 21, items: Array.from({ length: 21 }, () => entry) },
    ...['file:///tmp/private.pdf', '/tmp/private.pdf', 'javascript:alert(1)', 'https://secret:password@official.example/'].map(
      url => ({ total: 1, items: [{ ...entry, url }] })),
    { total: 1, items: [{ ...entry, checked_at: '1793900000' }] },
    { total: 1, items: [{ ...entry, reason: '/home/private/archive.bin' }] }];
  for (const container_refreshes of invalid) {
    await assert.rejects(readResearchStatus({ ingestion_issues: { container_refreshes } }), /Pendências de arquivos inválidas/);
  }
});

test('explains automatic source revalidation and counts pending stages without claiming completed links', () => {
  const { IngestionIssues } = loadTypeScript(path.join(__dirname, '../src/regional-settings.tsx'));
  const issues = { inspections: { total: 0, items: [] }, file_refreshes: { total: 0, items: [] },
    hierarchy_invalidations: { total: 25, items: [
      { source_id: 'official', source_label: 'Órgão oficial', url: 'https://official.example/concursos',
        reason: 'hierarchy_parent_changed', checked_at: 1793900000 },
      { source_id: 'official', source_label: 'Órgão oficial', url: 'https://official.example/concursos',
        reason: 'hierarchy_projection_pending', checked_at: 1793900000 },
    ] } };
  const markup = renderToStaticMarkup(React.createElement(IngestionIssues, { issues }));
  assert.match(markup, /leitura incompleta · 25/);
  assert.match(markup, /página oficial que indicava estes concursos mudou/);
  assert.match(markup, /última versão publicada e sinaliza a atualização pendente/);
  assert.match(markup, /atualização da situação dos concursos afetados está pendente/);
  assert.match(markup, /total soma etapas de processamento; um concurso pode ter mais de uma pendência/);
  assert.match(markup, /automaticamente quando a coleta estiver ativa/);
  assert.match(markup, /Mostrando até 20 exemplos/);
  assert.doesNotMatch(markup, /está revisando|está recalculando|hierarchy_parent_changed|hierarchy_projection_pending|vínculos já foram verificados|aprovar fonte/);
});

test('accepts optional source-revalidation issues alongside older status contracts', async () => {
  const entry = { source_id: 'official', source_label: 'Fonte', url: 'https://official.example/concursos',
    reason: 'hierarchy_parent_changed', checked_at: 1793900000 };
  for (const reason of ['hierarchy_parent_changed', 'hierarchy_projection_pending']) {
    const value = { ingestion_issues: { hierarchy_invalidations: { total: 1, items: [{ ...entry, reason }] } } };
    assert.deepEqual(await readResearchStatus(value), value);
  }
  assert.deepEqual(await readResearchStatus({}), {});
});

test('rejects invalid source-revalidation counts, reasons and unsafe source links', async () => {
  const entry = { source_id: 'official', source_label: 'Fonte', url: 'https://official.example/concursos',
    reason: 'hierarchy_parent_changed', checked_at: 1793900000 };
  const invalid = [null, { total: -1, items: [] }, { total: 0, items: [entry] },
    { total: 21, items: Array.from({ length: 21 }, () => entry) },
    ...[null, 'file:///tmp/private', '/tmp/private', 'javascript:alert(1)', 'https://secret:password@official.example/'].map(
      url => ({ total: 1, items: [{ ...entry, url }] })),
    { total: 1, items: [{ ...entry, checked_at: '1793900000' }] },
    { total: 1, items: [{ ...entry, reason: '/home/private/state' }] },
    { total: 1, items: [{ ...entry, source_label: '' }] }];
  for (const hierarchy_invalidations of invalid) {
    await assert.rejects(readResearchStatus({ ingestion_issues: { hierarchy_invalidations } }), /Atualizações de fontes inválidas/);
  }
});


test('explains unconfirmed opening identity without asking the user to approve files', () => {
  const { IngestionIssues } = loadTypeScript(path.join(__dirname, '../src/regional-settings.tsx'));
  const cases = [
    ['lead_official_row_header_conflict', /não corresponde ao cabeçalho do PDF/],
    ['operative_employing_issuer_unconfirmed', /simples menção ao nome do órgão não basta/],
    ['gazette_unit_relationship_unconfirmed', /edição inteira não foi atribuída ao concurso/],
    ['unique_opening_pdf_link_unconfirmed', /equipe de engenharia precisa ampliar o leitor/],
    ['explicit_dated_opening_header_missing', /prévia de até duas páginas/],
    ['lead_publication_date_conflict', /duas evidências foram preservadas/],
  ];
  for (const [reason, explanation] of cases) {
    const issues = { inspections: { total: 1, items: [{ source_id: 'institution', source_label: 'Órgão oficial',
      title: 'Edital', url: 'https://official.example/contest', reason }] }, file_refreshes: { total: 0, items: [] } };
    const markup = renderToStaticMarkup(React.createElement(IngestionIssues, { issues }));
    assert.match(markup, explanation);
    assert.doesNotMatch(markup, /suporte técnico adicional|aprovar arquivo|envie o PDF/);
    assert.ok(!markup.includes(reason));
  }
});
