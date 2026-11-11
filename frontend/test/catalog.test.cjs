const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const ts = require('typescript');

const source = fs.readFileSync(path.join(__dirname, '../src/api.ts'), 'utf8');
const catalog = {
  items: [{ id: '1', title: 'Teste', institution: 'Órgão', jurisdiction: 'state', status: 'published', role_status: 'confirmed_it', workplace: null, regime: null, source_url: 'https://example.org' }],
  last_published_at: null,
};

test('preliminary discoveries use authenticated pagination and reject unsafe official links', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const item = { id: 'candidate', title: 'Concurso', institution: 'Órgão', status: 'unknown', notice_id: null,
      source_url: 'https://official.example.org/concurso', processing_status: 'initial_inspection',
      profile_analysis_allowed: false, documents: [], document_counts: { inventoried: 1, downloaded: 0, inspected: 0, processed: 0 } };
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/discoveries?after=source%3A1');
      assert.equal(options.credentials, 'include');
      return { status: 200, ok: true, json: async () => ({ items: [item], next_cursor: null }) };
    };
    assert.equal((await api.discoveries('source:1')).items[0].profile_analysis_allowed, false);
    item.institution = null;
    assert.equal((await api.discoveries('source:1')).items[0].institution, null);
    item.institution = 123;
    await assert.rejects(api.discoveries('source:1'), /Descoberta inválida/);
    item.institution = 'Órgão';
    item.documents = [{ url: 'https://official.example.org/missing.pdf', kind: 'edital', analysis_on_demand: false,
      fetch: { state: 'succeeded', outcome: 'recovered', category: 'missing_url', resolved_url: 'https://official.example.org/new.pdf' } }];
    assert.equal((await api.discoveries('source:1')).items[0].documents[0].fetch.outcome, 'recovered');
    item.documents[0].fetch.resolved_url = 'javascript:alert(1)';
    await assert.rejects(api.discoveries('source:1'), /Documento da descoberta inválido/);
    item.documents = [];
    item.source_url = 'javascript:alert(1)';
    await assert.rejects(api.discoveries('source:1'), /Descoberta inválida/);
  } finally { global.fetch = originalFetch; }
});

test('sends preliminary contest chat with selected private materials and no profile analysis', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/chat');
      assert.equal(options.credentials, 'include');
      assert.deepEqual(JSON.parse(options.body), { question: 'Quais cargos?', workspace_id: 'workspace-1',
        document_ids: ['my-material'], include_profile: false });
      return { status: 200, ok: true, json: async () => ({ answer: 'Resposta', citations: [], unsupported_citations: false }) };
    };
    assert.equal((await api.chatWorkspace('Quais cargos?', 'workspace-1', ['my-material'])).answer, 'Resposta');
  } finally { global.fetch = originalFetch; }
});

async function loadApi(base) {
  const js = ts.transpileModule(source.replace('import.meta.env.VITE_API_BASE_URL', JSON.stringify(base)), {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2021 },
  }).outputText;
  return (await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)).api;
}

test('loads sourced research vocabulary through the authenticated API and rejects malformed references', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const vocabulary = JSON.parse(fs.readFileSync(path.join(__dirname, '../../backend/reference_data/it_research.json'), 'utf8'));
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/reference/research');
      assert.equal(options.credentials, 'include');
      return { status: 200, ok: true, json: async () => vocabulary };
    };
    assert.deepEqual(await api.researchReference(), vocabulary);
    global.fetch = async () => ({ status: 200, ok: true, json: async () => ({ ...vocabulary, role_terms: [null] }) });
    await assert.rejects(api.researchReference(), /Vocabulário de referência inválido/);
    const directory = { generated_at: '2026-10-31', national_summary: { states: 27, municipalities: 5571, sources: 1, municipalities_with_discovered_sources: 0, complete: false }, coverage: [],
      items: [{ id: 'channel', label: 'Diário', url: 'https://official.example.org/', branch: 'executive', kind: 'gazette', collection_status: 'unvalidated', provenance_url: 'https://directory.example.org/', definition: null }] };
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/reference/sources'); assert.equal(options.credentials, 'include');
      return { status: 200, ok: true, json: async () => directory };
    };
    assert.deepEqual(await api.sourceReference(), directory);
    directory.items[0].provenance_url = 'javascript:alert(1)';
    await assert.rejects(api.sourceReference(), /Canal de referência inválido/);
  } finally { global.fetch = originalFetch; }
});

test('loads the personalized catalog with credentials and never falls back to an unfiltered snapshot', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('https://api.example.org');
    const calls = [];
    global.fetch = async (url, options) => { calls.push([url, options]); return { status: 200, ok: true, json: async () => catalog }; };
    assert.deepEqual(await api.catalog(), catalog);
    assert.equal(calls.length, 1);
    assert.equal(calls[0][0], 'https://api.example.org/api/catalog?view=active');
    assert.equal(calls[0][1].cache, 'no-store');
    assert.equal(calls[0][1].credentials, 'include');
    global.fetch = async (url, options) => { calls.push([url, options]); return { status: 503, ok: false, json: async () => ({ detail: 'Indisponível.' }) }; };
    await assert.rejects(api.catalog(), /Indisponível/);
    assert.equal(calls.length, 2);
    assert.equal(calls.some(([url]) => url === '/catalog.json'), false);
    const sameOriginApi = await loadApi('');
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/catalog?view=active');
      assert.equal(options.credentials, 'include');
      return { status: 200, ok: true, json: async () => ({ items: [null], last_published_at: null }) };
    };
    await assert.rejects(sameOriginApi.catalog(), /Item de catálogo inválido/);
  } finally { global.fetch = originalFetch; }
});

test('preserves the server catalog window and rejects malformed period metadata', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const snapshot = { ...catalog, catalog_window: { years: 5, from_date: '2021-10-31', as_of: '2026-10-31' } };
    global.fetch = async () => ({ status: 200, ok: true, json: async () => snapshot });
    assert.deepEqual((await api.catalog()).catalog_window, snapshot.catalog_window);
    for (const invalid of [null, {}, { years: 0, from_date: '2022-10-31', as_of: '2026-10-31' },
      { years: 1.5, from_date: '2022-10-31', as_of: '2026-10-31' },
      { years: 4, from_date: null, as_of: '2026-10-31' }, { years: 4, from_date: '2022-10-31', as_of: 2026 }]) {
      snapshot.catalog_window = invalid;
      await assert.rejects(api.catalog(), /Período do catálogo inválido/);
    }
  } finally { global.fetch = originalFetch; }
});

test('loads persisted regions and submits canonical IDs to the user-owned preferences endpoint', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const preferences = { scopes: ['federal', 'municipal'], branches: ['legislative', 'judiciary'], search_terms: ['publicação de abertura'], role_terms: ['área escolhida'], states: [{ code: 'RS', name: 'Rio Grande do Sul', cities: [{ id: '4314902', name: 'Porto Alegre' }] }], configured: true, updated_at: '2026-10-31T12:00:00Z' };
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/preferences/regions');
      assert.equal(options.credentials, 'include');
      if (options.method) {
        assert.equal(options.method, 'PUT');
        assert.deepEqual(JSON.parse(options.body), { scopes: preferences.scopes, branches: preferences.branches, states: [{ code: 'RS', cities: [{ id: '4314902' }] }] });
      }
      return { ok: true, status: 200, json: async () => preferences };
    };
    assert.deepEqual(await api.regions(), preferences);
    assert.deepEqual(await api.saveRegions(preferences), preferences);
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/collection/refresh');
      assert.equal(options.method, 'POST');
      return { ok: true, status: 202, json: async () => ({ queued: true, source_count: 3 }) };
    };
    assert.equal((await api.refreshRegions()).source_count, 3);
    for (const invalid of [null, {}, { ...preferences, states: [null] }, { ...preferences, states: [preferences.states[0], preferences.states[0], preferences.states[0], preferences.states[0]] }]) {
      global.fetch = async () => ({ ok: true, status: 200, json: async () => invalid });
      await assert.rejects(api.regions(), /Configuração regional inválida/);
    }
    for (const invalid of [{ ...preferences, branches: ['unknown'] }, { ...preferences, branches: null }, { ...preferences, search_terms: [''] }, { ...preferences, role_terms: [1] }]) {
      global.fetch = async () => ({ ok: true, status: 200, json: async () => invalid });
      await assert.rejects(api.regions(), /Configuração de pesquisa inválida/);
    }
  } finally { global.fetch = originalFetch; }
});

test('loads states and municipalities from the geographic directory with response validation', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    global.fetch = async url => {
      assert.equal(url, '/api/regions/states');
      return { ok: true, status: 200, json: async () => ({ items: [{ id: '31', code: 'MG', name: 'Minas Gerais' }] }) };
    };
    assert.equal((await api.states()).items[0].code, 'MG');
    global.fetch = async url => {
      assert.equal(url, '/api/regions/states/MG/cities');
      return { ok: true, status: 200, json: async () => ({ items: [{ id: '3106200', name: 'Belo Horizonte', state_code: 'MG' }] }) };
    };
    assert.equal((await api.cities('MG')).items[0].id, '3106200');
    global.fetch = async () => ({ ok: true, status: 200, json: async () => ({ items: [null] }) });
    await assert.rejects(api.states(), /Lista de estados inválida/);
    await assert.rejects(api.cities('MG'), /Lista de cidades inválida/);
  } finally { global.fetch = originalFetch; }
});

test('loads and persists user-owned sources without injecting publisher definitions', async () => {
  const originalFetch = global.fetch;
  const source = { id: 'source-user-defined', label: 'Publicações escolhidas', url: 'https://publisher.example/acts', adapter: 'html', jurisdiction: 'state', branch: 'legislative', role: 'institution',
    geography: { jurisdiction: 'state', state: 'SC', municipality_id: null }, allowed_hosts: ['publisher.example'], path_prefix: '/acts', config: { include_terms: ['expressão escolhida'] }, enabled: true };
  try {
    const api = await loadApi('');
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/preferences/sources');
      assert.equal(options.credentials, 'include');
      if (options.method) { assert.equal(options.method, 'PUT'); assert.deepEqual(JSON.parse(options.body), { items: [source] }); }
      return { ok: true, status: 200, json: async () => ({ items: [source] }) };
    };
    assert.deepEqual((await api.researchSources()).items, [source]);
    assert.deepEqual((await api.saveResearchSources([source])).items, [source]);
    const organizer = { ...source, role: 'organizer' };
    global.fetch = async () => ({ ok: true, status: 200, json: async () => ({ items: [organizer] }) });
    assert.deepEqual((await api.researchSources()).items, [organizer]);
    for (const invalid of [null, { items: [null] }, { items: [{ ...source, url: 'javascript:alert(1)' }] }, { items: [{ ...source, adapter: 'publisher-specific' }] },
      { items: [{ ...source, branch: 'unknown' }] }, { items: [{ ...source, geography: { jurisdiction: 'municipal', state: 'SC', municipality_id: null } }] }]) {
      global.fetch = async () => ({ ok: true, status: 200, json: async () => invalid });
      await assert.rejects(api.researchSources(), /[Ff]onte/);
    }
  } finally { global.fetch = originalFetch; }
});

test('requests source freshness with the authenticated API and reports review errors', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('https://api.example.org');
    const status = { items: [{ source_id: 'dou', last_attempt: { checked_at: '2026-01-01T00:00:00Z', status: 'failed', limitation: 'HTTP 503' }, last_success: null }] };
    global.fetch = async (url, options) => {
      assert.equal(url, 'https://api.example.org/api/admin/source-status');
      assert.equal(options.credentials, 'include');
      return { status: 200, ok: true, json: async () => status };
    };
    assert.deepEqual(await api.sourceStatus(), status);
    global.fetch = async () => ({ status: 503, ok: false, json: async () => ({ detail: 'Revisão salva, mas snapshot indisponível; tente gerá-lo novamente.' }) });
    await assert.rejects(api.review({ observation_id: 1, evidence_document_url: 'https://example.org/edital', title: 'Edital', institution: 'Órgão', jurisdiction: 'mg', status: 'published', role_status: 'confirmed_it', workplace: 'MG', regime: 'clt', selection_kind: 'concurso' }), /Revisão salva, mas snapshot indisponível/);
  } finally {
    global.fetch = originalFetch;
  }
});

test('loads reviewed deadline history and submits an amendment against an existing opportunity', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const updated = { ...catalog, items: [{ ...catalog.items[0], revision: 2, registration_deadline: '2026-11-17', history: [
      { title: 'Edital', status: 'published', registration_deadline: '2026-11-10', source_url: 'https://example.org/edital', recorded_at: '2026-10-01T12:00:00Z' },
      { title: 'Edital', status: 'published', registration_deadline: '2026-11-17', source_url: 'https://example.org/retificacao', recorded_at: '2026-10-02T12:00:00Z' },
    ] }] };
    global.fetch = async () => ({ status: 200, ok: true, json: async () => updated });
    assert.deepEqual(await api.catalog(), updated);
    const review = { observation_id: 2, evidence_document_url: 'https://example.org/retificacao', opportunity_id: '1', expected_revision: 1, title: 'Edital', institution: 'Órgão', jurisdiction: 'mg', status: 'published', role_status: 'confirmed_it', workplace: 'MG', regime: 'clt', selection_kind: 'concurso', registration_deadline: '2026-11-17' };
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/admin/review');
      assert.equal(options.method, 'POST');
      assert.deepEqual(JSON.parse(options.body), review);
      return { status: 201, ok: true, json: async () => updated.items[0] };
    };
    assert.equal((await api.review(review)).registration_deadline, '2026-11-17');
    global.fetch = async () => ({ status: 409, ok: false, json: async () => ({ detail: 'O concurso foi atualizado por outra revisão.' }) });
    await assert.rejects(api.review(review), /atualizado por outra revisão/);
    global.fetch = async () => ({ status: 200, ok: true, json: async () => ({ ...updated, items: [{ ...updated.items[0], revision: -1 }] }) });
    await assert.rejects(api.catalog(), /Revisão inválida/);
    global.fetch = async () => ({ status: 200, ok: true, json: async () => ({ ...updated, items: [{ ...updated.items[0], history: [null] }] }) });
    await assert.rejects(api.catalog(), /Histórico inválido/);
  } finally {
    global.fetch = originalFetch;
  }
});

test('discovers configured sources and sends the selected official documents to chat', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const sources = { items: [{ id: 'trt3', label: 'TRT3', jurisdiction: 'federal', coverage: 'Página oficial de concursos', url: 'https://official.example/concursos' }] };
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/admin/sources');
      assert.equal(options.credentials, 'include');
      return { ok: true, status: 200, json: async () => sources };
    };
    assert.deepEqual(await api.sources(), sources);
    const documents = { items: [{ id: 'official-1', title: 'Prova', url: 'https://bank.example/prova.pdf', kind: 'exam', status: 'extracted', extracted_pages: 10 }] };
    global.fetch = async url => {
      assert.equal(url, '/api/catalog/a%2Fb/documents');
      return { ok: true, status: 200, json: async () => documents };
    };
    assert.deepEqual(await api.officialDocuments('a/b'), documents);
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/chat');
      const payload = JSON.parse(options.body);
      assert.deepEqual(payload.official_document_ids, ['official-1']);
      assert.equal(payload.opportunity_id, 'a/b');
      return { ok: true, status: 200, json: async () => ({ answer: 'Resposta [1]', citations: [] }) };
    };
    await api.chat('Pergunta', [], true, 'a/b', ['official-1']);
  } finally {
    global.fetch = originalFetch;
  }
});

test('loads, follows and unfollows contests without starting historical collection', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('https://api.example.org');
    const calls = [];
    global.fetch = async (url, options) => {
      calls.push({ url, options });
      assert.equal(options.credentials, 'include');
      if (url.endsWith('/history')) return { ok: true, status: 202, json: async () => ({ queued: true, limitation: 'Busca enfileirada.' }) };
      return { ok: true, status: 200, json: async () => url.endsWith('/saved') && !options.method ? { items: ['a/b'] } : { ok: true } };
    };
    assert.deepEqual(await api.saved(), { items: ['a/b'] });
    assert.deepEqual(await api.save('a/b'), { ok: true });
    assert.equal(calls.length, 2);
    assert.equal(calls[1].url, 'https://api.example.org/api/saved');
    assert.equal(calls[1].options.method, 'POST');
    assert.equal(calls[1].options.headers['Content-Type'], 'application/json');
    assert.deepEqual(JSON.parse(calls[1].options.body), { opportunity_id: 'a/b' });
    assert.deepEqual(await api.unsave('a/b'), { ok: true });
    assert.equal(calls[2].url, 'https://api.example.org/api/saved/a%2Fb');
    assert.equal(calls[2].options.method, 'DELETE');
    assert.equal(calls.length, 3);
    assert.equal((await api.fetchHistory('a/b')).queued, true);
    assert.equal(calls.length, 4);
    assert.equal(calls[3].url, 'https://api.example.org/api/admin/history');
    assert.equal(calls[3].options.method, 'POST');
    assert.deepEqual(JSON.parse(calls[3].options.body), { opportunity_id: 'a/b' });
    for (const invalid of [null, {}, { items: [null] }, { items: 'a/b' }]) {
      global.fetch = async () => ({ ok: true, status: 200, json: async () => invalid });
      await assert.rejects(api.saved(), /Concursos acompanhados inválidos/);
    }
  } finally { global.fetch = originalFetch; }
});

test('requests older gazette data and follows review pagination cursors', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/admin/refresh');
      assert.deepEqual(JSON.parse(options.body), { source_id: 'mg', lookback_days: 365 });
      return { ok: true, status: 202, json: async () => ({ queued: true, limitation: 'Verificação enfileirada.' }) };
    };
    assert.equal((await api.refresh('mg', 365)).queued, true);
    global.fetch = async url => {
      assert.equal(url, '/api/admin/observations?before_id=123');
      return { ok: true, status: 200, json: async () => ({ items: [], next_cursor: null }) };
    };
    assert.deepEqual(await api.observations(123), { items: [], next_cursor: null });
  } finally {
    global.fetch = originalFetch;
  }
});

test('loads distinct collection counts and validates the official publication trail', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const coverage = { unique_publications: 225, unique_documents: 24, published_contests: 2, sources: [] };
    global.fetch = async url => {
      assert.equal(url, '/api/coverage');
      return { ok: true, status: 200, json: async () => coverage };
    };
    assert.deepEqual(await api.coverage(), coverage);
    const details = { notice_id: '1/2026', notice_url: 'https://official.example/edital.pdf', notice_sha256: 'original',
      banca: { name: 'FGV', source_url: 'https://official.example/edital.pdf', page: 1, passage: 'Banca FGV' },
      it_roles: [{ title: 'Analista de TI', source_url: 'https://official.example/edital.pdf', page: 2, passage: 'Cargo: Analista de TI' }],
      diary_origin: { act_url: 'https://www.in.gov.br/web/dou/-/ato', published_at: '2026-01-01' } };
    global.fetch = async () => ({ ok: true, status: 200, json: async () => ({ ...catalog, items: [{ ...catalog.items[0], details }] }) });
    assert.equal((await api.catalog()).items[0].details.banca.name, 'FGV');
    details.diary_origin.act_url = 'javascript:alert(1)';
    await assert.rejects(api.catalog(), /Origem no diário inválida/);
  } finally { global.fetch = originalFetch; }
});

test('accepts geography-only authorizations without treating their metadata as an opening notice', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const entry = { ...catalog.items[0], status: 'authorized', details: { geography: { jurisdiction: 'federal' } } };
    global.fetch = async () => ({ ok: true, status: 200, json: async () => ({ ...catalog, items: [entry] }) });
    assert.deepEqual((await api.catalog()).items[0].details, { geography: { jurisdiction: 'federal' } });
    for (const jurisdiction of ['federal', 'state', 'municipal']) {
      entry.details = { geography: { jurisdiction, state: 'MG', state_code: 'MG', municipality_id: '3106200' } };
      assert.equal((await api.catalog()).items[0].details.geography.jurisdiction, jurisdiction);
    }
    for (const geography of [null, [], 'federal', { jurisdiction: 'unknown' }, { jurisdiction: 'mg' }, { jurisdiction: 'bh' }, { state: 'invalid' }, { state_code: 31 }, { municipality_id: '123' }]) {
      entry.details = { geography };
      await assert.rejects(api.catalog(), /Geografia do concurso inválida/);
    }
    for (const details of [[], { geography: { jurisdiction: 'federal' }, notice_id: '1/2026' },
      { notice_url: 'javascript:alert(1)' }, { notice_id: null, notice_url: 'https://official.example/edital.pdf', it_roles: [null] }]) {
      entry.details = details;
      await assert.rejects(api.catalog(), /Evidência do edital inválida/);
    }
  } finally { global.fetch = originalFetch; }
});

test('accepts five lifecycle stages and legacy exam data and rejects unsafe stage evidence or invalid aliases', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const lifecycle = { stage: 'authorized', as_of: '2026-10-31', basis: 'official_authorization',
      registration_opens_at: null, registration_closes_at: null, exam_date: null, unknown_fields: ['exam_date'],
      evidence: { registration_opening: [], registration_deadline: [], exam_schedule: [], exam_completion: [], finalization: [] } };
    const entry = { ...catalog.items[0], search_aliases: ['Bacen', 'BCB'], lifecycle };
    global.fetch = async () => ({ ok: true, status: 200, json: async () => ({ ...catalog, items: [entry] }) });
    for (const stage of ['authorized', 'published', 'registration_open', 'registration_closed', 'exam_completed', 'finalized']) {
      lifecycle.stage = stage;
      assert.equal((await api.catalog()).items[0].lifecycle.stage, stage);
    }
    lifecycle.stage = 'exam_completed';
    lifecycle.exam_date = '2026-10-30';
    lifecycle.exam_dates = ['2026-10-29', '2026-10-30'];
    for (const basis of ['elapsed_exam_date', 'official_exam_completion']) {
      lifecycle.basis = basis;
      assert.equal((await api.catalog()).items[0].lifecycle.basis, basis);
    }
    lifecycle.exam_dates = [null];
    await assert.rejects(api.catalog(), /Situação do concurso inválida/);
    lifecycle.exam_dates = ['2026-10-29', '2026-10-30'];
    lifecycle.basis = 'unverified_exam_date';
    await assert.rejects(api.catalog(), /Situação do concurso inválida/);
    lifecycle.basis = 'official_final_homologation';
    lifecycle.evidence.finalization.push({ source_url: 'javascript:alert(1)', page: 1, passage: 'Homologação do resultado final.' });
    await assert.rejects(api.catalog(), /Evidência da situação inválida/);
    lifecycle.evidence.finalization = [];
    lifecycle.schedule_interrupted = true;
    lifecycle.interruption_evidence = [{ source_url: 'https://official.example/suspensao', page: 1, passage: 'Cronograma suspenso.' }];
    assert.equal((await api.catalog()).items[0].lifecycle.schedule_interrupted, true);
    lifecycle.interruption_evidence[0].source_url = 'javascript:alert(1)';
    await assert.rejects(api.catalog(), /Evidência da situação inválida/);
    lifecycle.interruption_evidence = [];
    lifecycle.schedule_interrupted = 'yes';
    await assert.rejects(api.catalog(), /Situação do concurso inválida/);
    lifecycle.schedule_interrupted = false;
    lifecycle.stage = 'made_up';
    await assert.rejects(api.catalog(), /Situação do concurso inválida/);
    lifecycle.stage = 'authorized';
    entry.search_aliases = [null];
    await assert.rejects(api.catalog(), /Siglas de busca inválidas/);
  } finally { global.fetch = originalFetch; }
});

test('requests followed and historical views through authenticated catalog API', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const calls = [];
    global.fetch = async (url, options) => {
      calls.push(url);
      assert.equal(options.credentials, 'include');
      return { status: 200, ok: true, json: async () => catalog };
    };
    await api.catalog('followed');
    await api.catalog('history');
    assert.deepEqual(calls, ['/api/catalog?view=followed', '/api/catalog?view=history']);
  } finally { global.fetch = originalFetch; }
});

test('rejects impossible processed-page counts from the official documents API', async () => {
  const previous = global.fetch;
  try {
    global.fetch = async () => ({ ok: true, status: 200, json: async () => ({ items: [
      { processing_coverage: { status: 'partial', accepted_pages: 11, total_pages: 10 } },
    ] }) });
    const api = await loadApi('');
    await assert.rejects(api.officialDocuments('fixture'), /Cobertura do documento inválida/);
  } finally { global.fetch = previous; }
});

test('checks validation totals and failed-page identities at the API boundary', async () => {
  const originalFetch = global.fetch;
  const item = { id: 'fixture', title: 'Concurso', institution: null, status: 'published',
    source_url: 'https://official.example.org/contest', processing_status: 'initial_inspection', profile_analysis_allowed: false,
    document_counts: { inventoried: 1, downloaded: 1, inspected: 0, processed: 0 },
    documents: [{ url: 'https://official.example.org/file.pdf', kind: 'edital', analysis_on_demand: false,
      validation_progress: { state: 'validation_rejected', queue_state: 'idle', scheduled_retry_at: null, revision: 'a'.repeat(64), checked_at: null,
        total_pages: 3, accepted_pages: 2, rejected_pages: 1, unresolved_pages: 0, pending_pages: 0,
        rejected_page_numbers: [22], unresolved_page_numbers: [] } }] };
  try {
    const api = await loadApi('');
    global.fetch = async () => ({ status: 200, ok: true, json: async () => item });
    assert.equal((await api.discovery('fixture')).documents[0].validation_progress.rejected_pages, 1);
    item.documents[0].validation_progress.accepted_pages = 3;
    await assert.rejects(api.discovery('fixture'), /Documento da descoberta inválido/);
    item.documents[0].validation_progress.accepted_pages = 2;
    item.documents[0].validation_progress.rejected_page_numbers = [];
    await assert.rejects(api.discovery('fixture'), /Documento da descoberta inválido/);
  } finally { global.fetch = originalFetch; }
});

test('published details are revalidated as catalog data and bypass browser caching', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/catalog/a%2Fb'); assert.equal(options.cache, 'no-store');
      return { status: 200, ok: true, json: async () => catalog.items[0] };
    };
    assert.equal((await api.detail('a/b')).title, 'Teste');
    global.fetch = async () => ({ status: 200, ok: true, json: async () => ({ id: 'incomplete' }) });
    await assert.rejects(api.detail('a/b'), /Item de catálogo inválido/);
  } finally { global.fetch = originalFetch; }
});

test('official library accepts only valid evidence revisions', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const payload = { items: [], evidence_revision: 'a'.repeat(64) };
    global.fetch = async () => ({ status: 200, ok: true, json: async () => payload });
    assert.equal((await api.officialDocuments('fixture')).evidence_revision, payload.evidence_revision);
    payload.evidence_revision = 'bad';
    await assert.rejects(api.officialDocuments('fixture'), /Versão das evidências inválida/);
  } finally { global.fetch = originalFetch; }
});

test('replay diagnostics cannot advertise evidence or profile access', async () => {
  const originalFetch = global.fetch;
  try {
    const api = await loadApi('');
    const payload = { id: 'fixture', source_url: 'https://official.example.org/contest', documents: [],
      content_available: false, profile_analysis_allowed: false };
    global.fetch = async (url, options) => {
      assert.equal(url, '/api/discoveries/fixture/progress'); assert.equal(options.cache, 'no-store');
      return { status: 200, ok: true, json: async () => payload };
    };
    assert.equal((await api.discoveryProgress('fixture')).content_available, false);
    payload.content_available = true;
    await assert.rejects(api.discoveryProgress('fixture'), /Andamento inválido/);
  } finally { global.fetch = originalFetch; }
});
