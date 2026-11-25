import React, {useEffect, useMemo, useState} from 'react';

const spheres = {federal: 'Federal', state: 'Estadual e distrital', municipal: 'Municipal'};
const powers = {
  executive: 'Executivo', legislative: 'Legislativo', judiciary: 'Judiciário',
  independent: 'Instituições independentes',
};
const statuses = {
  checked: ['Com verificação', 'Há registro de uma consulta automática com evidência para a fonte associada.'],
  enrolled: ['Agendado', 'Há uma rotina de consulta associada. A verificação com evidência ainda está pendente.'],
  registered: ['Fonte cadastrada', 'Há um Diário cadastrado para este recorte. O agendamento ainda está pendente.'],
  missing: ['Diário a identificar', 'O cadastro ainda precisa de um Diário identificado para este recorte.'],
} as const;
type Status = keyof typeof statuses;
type Scope = {
  id: string; city: string; uf: string; status: Status;
  sphere: keyof typeof spheres; power: keyof typeof powers; normalized: string;
};
type Snapshot = {date: Date; scopes: Scope[]};
const emptyFilters = {sphere: '', uf: '', power: '', place: '', status: ''};
type Filters = typeof emptyFilters;
const pageSize = 20;
const number = new Intl.NumberFormat('pt-BR');
const portuguese = new Intl.Collator('pt-BR');
const normalize = (text: string) => text.normalize('NFD').replace(/\p{Mark}/gu, '').toLowerCase().trim();
const owns = <T extends object>(obj: T, key: string): key is Extract<keyof T, string> => Object.hasOwn(obj, key);

function readSnapshot(input: unknown): Snapshot {
  if (!input || typeof input !== 'object' || !('as_of' in input) || typeof input.as_of !== 'string'
    || !('rows' in input) || !Array.isArray(input.rows) || !input.rows.length) throw new Error('Inventário inválido');
  const date = new Date(input.as_of);
  if (!Number.isFinite(date.valueOf())) throw new Error('Data inválida');
  const ids = new Set<string>();
  const scopes = input.rows.map((row: unknown) => {
    if (!Array.isArray(row) || row.length !== 4 || row.some(value => typeof value !== 'string'))
      throw new Error('Registro inválido');
    const [id, city, uf, status] = row as string[];
    const [sphere, power] = id.split(':');
    if (!owns(spheres, sphere) || !owns(powers, power) || !owns(statuses, status) || !city.trim() || ids.has(id))
      throw new Error('Recorte inválido');
    ids.add(id);
    return {id, city, uf, status, sphere, power, normalized: normalize(city)};
  });
  scopes.sort((a, b) => portuguese.compare(a.city, b.city) || a.uf.localeCompare(b.uf)
    || portuguese.compare(powers[a.power], powers[b.power]));
  return {date, scopes};
}

function ScopeFilters({value, ufs, change}: {
  value: Filters; ufs: string[]; change: (next: Filters) => void;
}) {
  function select(key: keyof Filters, label: string, options: Record<string, string>, clear: string) {
    return <label>{label}<select aria-label={label} value={value[key]} onChange={event => change({...value, [key]: event.target.value})}>
      <option value="">{clear}</option>
      {Object.entries(options).map(([id, text]) => <option key={id} value={id}>{text}</option>)}
    </select></label>;
  }
  return <div className="coverage-filters" role="search" aria-label="Filtrar a cobertura das fontes">
    <label>Localidade<input type="search" placeholder="Nome do município ou estado" value={value.place}
      onChange={event => change({...value, place: event.target.value})}/></label>
    {select('sphere', 'Esfera', spheres, 'Todas as esferas')}
    {select('uf', 'UF', Object.fromEntries(ufs.map(uf => [uf, uf])), 'Todas as UFs')}
    {select('power', 'Poder ou instituição', powers, 'Todos')}
    {select('status', 'Situação da fonte', Object.fromEntries(Object.entries(statuses).map(([id, [name]]) => [id, name])), 'Todas')}
    {Object.values(value).some(Boolean) && <button type="button" onClick={() => change(emptyFilters)}>Limpar filtros</button>}
  </div>;
}

function CoverageList({snapshot}: {snapshot: Snapshot}) {
  const [filters, setFilters] = useState(emptyFilters);
  const [page, setPage] = useState(0);
  const ufs = useMemo(() => [...new Set(snapshot.scopes.filter(s => s.sphere !== 'federal').map(s => s.uf))].sort(), [snapshot]);
  const rows = useMemo(() => {
    const term = normalize(filters.place);
    return snapshot.scopes.filter(s => (!filters.sphere || s.sphere === filters.sphere)
      && (!filters.power || s.power === filters.power) && (!filters.uf || s.uf === filters.uf)
      && (!filters.status || s.status === filters.status) && (!term || s.normalized.includes(term)));
  }, [filters, snapshot]);
  const counts = rows.reduce((sum, s) => {sum[s.status]++; return sum;}, {checked: 0, enrolled: 0, registered: 0, missing: 0});
  const totalPages = Math.ceil(rows.length / pageSize);
  return <>
    <ScopeFilters value={filters} ufs={ufs} change={next => {setFilters(next); setPage(0);}} />
    <dl className="coverage-summary">
      {Object.entries(statuses).map(([id, [name, meaning]]) => <div key={id} data-state={id}>
        <dt>{name}</dt><dd><strong>{number.format(counts[id as Status])}</strong> <span>{meaning}</span></dd>
      </div>)}
    </dl>
    <p className="coverage-count" role="status">{number.format(rows.length)} {rows.length === 1 ? 'recorte encontrado' : 'recortes encontrados'}</p>
    {rows.length > 0 ? <>
      <div className="coverage-table-wrap"><table className="coverage-table" aria-label="Cobertura por localidade e poder"><thead>
        <tr><th scope="col">Localidade</th><th scope="col">Esfera</th><th scope="col">Poder ou instituição</th><th scope="col">Situação</th></tr>
      </thead><tbody>{rows.slice(page * pageSize, (page + 1) * pageSize).map(s => <tr key={s.id}>
        <th scope="row">{s.city}{s.sphere === 'municipal' && <small> · {s.uf}</small>}</th>
        <td>{spheres[s.sphere]}</td><td>{powers[s.power]}</td>
        <td><span className="coverage-status" data-state={s.status}>{statuses[s.status][0]}</span></td>
      </tr>)}</tbody></table></div>
      {totalPages > 1 && <nav className="coverage-pagination" aria-label="Paginação da cobertura">
        <button type="button" disabled={page === 0} onClick={() => setPage(page - 1)}>Anterior</button>
        <span aria-live="polite">Página {number.format(page + 1)} de {number.format(totalPages)}</span>
        <button type="button" disabled={page + 1 === totalPages} onClick={() => setPage(page + 1)}>Próxima</button>
      </nav>}
    </> : <p>Altere os filtros para consultar outras localidades, poderes ou situações.</p>}
  </>;
}

/** Consulta pública do inventário de fontes por esfera, poder e localidade. */
export function Coverage() {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]);
    void fetch('/cobertura.json', {signal, cache: 'no-cache'}).then(async response => {
      if (!response.ok || response.headers.get('content-type')?.split(';')[0].trim() !== 'application/json')
        throw new Error('Levantamento indisponível');
      const data = readSnapshot(await response.json());
      if (!controller.signal.aborted) setSnapshot(data);
    }).catch(() => {if (!controller.signal.aborted) setFailed(true);});
    return () => controller.abort();
  }, [attempt]);
  return <section className="coverage-view" aria-label="Cobertura das fontes oficiais">
    <div className="coverage-intro"><h2>Fontes por localidade</h2>
      <p>Cada recorte combina uma localidade e um poder ou instituição. Um Diário pode atender vários recortes.
        Uma consulta registrada pode cobrir apenas parte das publicações.</p>
      {snapshot && <p>Levantamento de <time dateTime={snapshot.date.toISOString()}>
        {new Intl.DateTimeFormat('pt-BR', {dateStyle: 'long', timeStyle: 'short', timeZone: 'America/Sao_Paulo'}).format(snapshot.date)}
      </time> (horário de Brasília).</p>}
    </div>
    {snapshot ? <CoverageList snapshot={snapshot} /> : failed ? <>
      <p role="status">Não foi possível carregar o levantamento das fontes.</p>
      <button type="button" onClick={() => {setFailed(false); setAttempt(attempt + 1);}}>Tentar novamente</button>
    </> : <p role="status">Carregando o levantamento das fontes…</p>}
  </section>;
}
