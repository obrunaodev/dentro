"""Private development API and public catalog; do not expose without hardening."""
import os
import secrets
import hashlib
import json
from datetime import date
from pathlib import Path
from urllib.parse import unquote
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from agent_service import AssistantError, answer_question
from .collection import configured_targets
from .domain import Opportunity, publication_category
from .postgres import open_repository
from .pdf_text import ExtractionError, extract_pdf
from .pdf_refresh import refresh_pdf_text
from .official_context import document_metadata, official_documents
from .contest_context import contest_context
from .review_pages import observation_page
from .snapshot import read_snapshot
from .catalog_projection import request_snapshot, catalog_items, catalog_publication_pending
from .lifecycle import refresh_lifecycle, profile_analysis_allowed
from .catalog_window import catalog_window, contest_age, within_catalog_window
from .regions import IBGEDirectory, RegionDirectoryError, region_match
from .coverage_cache import CollectionCoverageCache
from .catalog_search import personalized_catalog
from .catalog_eligibility import visible_catalog, catalog_eligibility
from .history_context import history_research
from reference_data import research_terms
from collectors.catalog_scope import CATALOG_YEARS
from .source_registry import SourceRegistry, RegistryNotInitialized
from .job_queue import JobQueue
from .discovery_registry import DiscoveryRegistry
from .source_review import review_page, decide_source, ReviewConflict
from .research_workflow import request_research, research_status
from .ingestion_replay_guard import pending_replay_workspaces, replay_read_lock
from .ingestion_routes import RouteChanged
from .ingestion_storage import IngestionContention


DATA_DIR = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
SNAPSHOT_PATH = os.environ.get('DENTRO_PUBLIC_SNAPSHOT', str(DATA_DIR / 'public' / 'catalog.json'))
REPO = open_repository(DATA_DIR, os.environ.get('DATABASE_URL'))
REGION_DIRECTORY = IBGEDirectory(DATA_DIR / 'region-directory')
COVERAGE_CACHE = CollectionCoverageCache()
BOOTSTRAP_PASSWORD = os.environ.get('DENTRO_BOOTSTRAP_PASSWORD')
if BOOTSTRAP_PASSWORD and not REPO.user_exists('admin'):
    REPO.create_user('admin', BOOTSTRAP_PASSWORD, role='admin')

ALLOWED_ORIGINS = [s for s in os.environ.get('DENTRO_ALLOWED_ORIGINS', 'http://localhost:5173').split(',') if s]
SECURE_COOKIE = os.environ.get('DENTRO_SECURE_COOKIE', '1') == '1'
app = FastAPI(title='Dentro development API')
app.add_middleware(CORSMiddleware, allow_origins=ALLOWED_ORIGINS, allow_credentials=True,
                   allow_methods=['GET', 'POST', 'PUT', 'DELETE'],
                   allow_headers=['Content-Type', 'X-Document-Title'])


@app.exception_handler(IngestionContention)
async def ingestion_contention_response(request: Request, error: IngestionContention):
    """Report temporary ingestion lock contention without treating evidence as stale."""
    return JSONResponse(status_code=503, content={'detail': 'Dados em atualização. Tente novamente.'},
                        headers={'Retry-After': '1', 'Cache-Control': 'no-store'})


@app.middleware('http')
async def reject_untrusted_origins(request: Request, call_next):
    origin = request.headers.get('origin')
    if request.method in ('POST', 'PUT', 'DELETE') and origin and origin not in ALLOWED_ORIGINS:
        return Response(status_code=403, headers={'Cache-Control': 'no-store'})
    response = await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


class Profile(BaseModel):
    profile_text: str = Field(max_length=50000)


class RegionCity(BaseModel):
    id: str = Field(pattern=r'^\d{7}$')


class RegionState(BaseModel):
    code: str = Field(pattern=r'^[A-Z]{2}$')
    cities: list[RegionCity] = Field(default_factory=list, max_length=3)


class RegionPreferences(BaseModel):
    scopes: list[Literal['federal', 'state', 'municipal']] = Field(max_length=3)
    states: list[RegionState] = Field(max_length=3)
    branches: list[Literal['executive', 'legislative', 'judiciary', 'independent']] = Field(default_factory=list, max_length=4)
    search_terms: list[str] = Field(default_factory=list, max_length=30)
    role_terms: list[str] = Field(default_factory=list, max_length=500)


class SourcePreferences(BaseModel):
    items: list[dict] = Field(max_length=100)


class SaveTarget(BaseModel):
    opportunity_id: str = Field(min_length=1, max_length=200)


class RefreshRequest(BaseModel):
    source_id: str
    lookback_days: int = Field(default=7, ge=1, le=CATALOG_YEARS * 366)


class RegistryUpdate(BaseModel):
    expected_revision: int = Field(ge=1)
    entry: dict


class SourceDecision(BaseModel):
    expected_revision: int = Field(ge=1)
    action: Literal['approve', 'reject']
    note: str = Field(min_length=1, max_length=2000)
    institution: str = Field(default='', max_length=160)
    evidence_url: str = Field(default='', max_length=2048)
    identity_confirmed: bool = False
    jurisdiction: Literal['federal', 'state', 'municipal'] | None = None
    branch: Literal['executive', 'legislative', 'judiciary', 'independent'] | None = None
    state: str | None = Field(default=None, max_length=2)
    municipality_id: str | None = Field(default=None, max_length=7)


class HistoryRequest(BaseModel):
    opportunity_id: str = Field(min_length=1, max_length=200)


class ReviewRequest(BaseModel):
    observation_id: int
    opportunity_id: str | None = Field(default=None, min_length=1, max_length=200)
    expected_revision: int | None = Field(default=None, ge=0)
    evidence_document_url: str | None = Field(default=None, max_length=2048)
    title: str = Field(min_length=1, max_length=300)
    institution: str = Field(min_length=1, max_length=300)
    jurisdiction: Literal['federal', 'state', 'municipal']
    state_code: str | None = Field(default=None, pattern=r'^[A-Z]{2}$')
    municipality_id: str | None = Field(default=None, pattern=r'^\d{7}$')
    status: Literal['authorized', 'published', 'closed']
    role_status: Literal['confirmed_it', 'unconfirmed', 'other']
    workplace: str | None = Field(default=None, max_length=200)
    regime: Literal['statutory', 'clt', 'unknown']
    selection_kind: Literal['concurso', 'simplified', 'unknown']
    registration_deadline: date | None = None


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    document_ids: list[str] = Field(default_factory=list, max_length=100)
    include_profile: bool = False
    opportunity_id: str | None = None
    workspace_id: str | None = Field(default=None, min_length=1, max_length=200)
    # Official libraries can exceed 100 publications; membership is checked against the contest below.
    official_document_ids: list[str] | None = None


def current_user(request: Request) -> dict:
    token = request.cookies.get('dentro_session', '')
    user = REPO.session_user(token) if token else None
    if not user:
        raise HTTPException(status_code=401, detail='Autenticação necessária.')
    return user


@app.get('/api/health')
def health():
    return {'status': 'ok', 'storage': 'postgresql'}


@app.get('/api/catalog')
def catalog(request: Request = None, view: str = 'active'):
    with replay_read_lock(REPO) as db:
        return _catalog_guarded(request, view, db)


def _catalog_guarded(request, view, db):
    if view not in ('active', 'followed', 'history'):
        raise HTTPException(status_code=422, detail='Visão de catálogo inválida.')
    try:
        snapshot = read_snapshot(SNAPSHOT_PATH)
        from .observation_consumers import consumer_current
        snapshot['items'] = [item for item in snapshot['items']
                             if consumer_current(db, item['id'], revision=item.get('revision', 0))]
        snapshot['catalog_window'] = catalog_window()
        snapshot['items'] = [item for item in snapshot['items']
                             if within_catalog_window(item.get('catalog_age') or contest_age(item, []))]
        for item in snapshot['items']:
            item['lifecycle'] = refresh_lifecycle(item)
            item['profile_analysis_allowed'] = catalog_eligibility(item)['eligible']
        user = optional_user(request)
        if user is not None:
            preferences = REPO.get_region_preferences(user['id'])
            snapshot['items'] = personalized_catalog(snapshot['items'], preferences)
            snapshot['regions_configured'] = preferences['configured']
        if view != 'active':
            if user is None:
                raise HTTPException(status_code=401, detail='Autenticação necessária.')
            # Saved records survive geography changes and the rolling discovery cutoff.
            retained = []
            for identity in REPO.saved(user['id']):
                retained.extend(catalog_items(REPO, identity))
            snapshot['items'] = retained
        snapshot['items'] = visible_catalog(snapshot['items'], REPO.saved(user['id']) if user else (), view)
        pending_ids = pending_replay_workspaces(REPO, [item['id'] for item in snapshot['items']], connection=db)
        snapshot['items'] = [item for item in snapshot['items'] if item['id'] not in pending_ids]
        snapshot['view'] = view
        snapshot['catalog_pending'] = bool(pending_ids) or catalog_publication_pending(REPO)
        phases = [(item['id'], item['lifecycle']['stage']) for item in snapshot['items']]
        snapshot['catalog_revision'] = hashlib.sha256(json.dumps(
            [snapshot['last_published_at'], snapshot['catalog_window'], phases, snapshot['catalog_pending']], sort_keys=True).encode()).hexdigest()
        return snapshot
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail='Snapshot indisponível.') from exc


@app.get('/api/discoveries')
def discoveries(request: Request, after: str = '', limit: int = 30):
    """Expose preliminary discoveries separately from confirmed opportunities."""
    from .workspace_views import preliminary_workspaces
    user = current_user(request)
    if len(after) > 100 or not 1 <= limit <= 100:
        raise HTTPException(422, 'Paginação inválida.')
    revision = replay_revision()
    result = preliminary_workspaces(REPO, REPO.get_region_preferences(user['id']), after, limit)
    with replay_read_lock(REPO) as db:
        require_same_replay_revision(db, revision)
        pending = pending_replay_workspaces(REPO, [item['id'] for item in result['items']], connection=db)
        result['items'] = [item for item in result['items'] if item['id'] not in pending]
        return result


@app.get('/api/discoveries/{identity}')
def discovery_details(identity: str, request: Request):
    """Return the scoped document checklist and ordered official publications for one preliminary concurso."""
    from .workspace_views import preliminary_workspaces, workspace_timeline
    user = current_user(request)
    identity = REPO.canonical_opportunity_id(identity)
    revision = replay_revision(identity)
    result = preliminary_workspaces(REPO, REPO.get_region_preferences(user['id']), identity=identity,
                                    retained=identity in REPO.saved(user['id']))
    if not result['items']:
        raise HTTPException(404, 'Concurso em verificação não encontrado.')
    timeline = workspace_timeline(REPO, identity)
    with replay_read_lock(REPO) as db:
        require_same_replay_revision(db, revision)
        require_replay_current(identity, db)
        return {**result['items'][0], 'timeline': timeline}


@app.get('/api/discoveries/{identity}/progress')
def discovery_validation_progress(identity: str, request: Request):
    """Expose processing diagnostics during replay without authorizing evidence access."""
    from .workspace_validation_progress import workspace_validation_progress
    user=current_user(request)
    identity=REPO.canonical_opportunity_id(identity)
    result=workspace_validation_progress(REPO,identity,REPO.get_region_preferences(user['id']),REPO.saved(user['id']))
    if result is None:raise HTTPException(404,'Andamento não encontrado para sua pesquisa.')
    return result


@app.get('/api/runtime')
def runtime_status():
    """Expose operational feature availability without model credentials or infrastructure details."""
    return {'agent_enabled': os.environ.get('DENTRO_AGENT_ENABLED', '1') == '1',
            'contest_first': os.environ.get('DENTRO_CONTEST_FIRST') == '1'}


@app.get('/api/coverage')
def collection_coverage(request: Request = None):
    """Expose unique collection counts and historical progress without internal cursors."""
    coverage, statuses = COVERAGE_CACHE.read(REPO)
    from .extraction_jobs import extraction_summary
    coverage['extraction'] = extraction_summary(REPO)
    with REPO.connection() as db:
        coverage['candidate_admission'] = [dict(row) for row in db.execute(
            'SELECT action,reason,COUNT(*) AS count FROM contest_candidates GROUP BY action,reason')]
    published = catalog(request)
    coverage['published_contests'] = len(published['items'])
    coverage['catalog_revision'] = published['catalog_revision']
    user = optional_user(request)
    definitions = configured_targets(REPO, user['id']) if user else []
    selected = {item['id'] for item in definitions}
    coverage['sources'] = [item for item in coverage['sources'] if item['source_id'] in selected]
    labels = {item['id']: item['label'] for item in definitions}
    for source in coverage['sources']:
        source['label'] = labels[source['source_id']]
    coverage['configured_sources'] = len(definitions)
    from .ingestion_account_coverage import account_ingestion_coverage
    coverage['ingestion_v2'] = account_ingestion_coverage(REPO, definitions)
    coverage['legacy_metrics'] = {'basis': 'Legacy collection tables only; excludes ingestion v2 resources.',
        'configured_sources': len(definitions), 'source_rows': len(coverage['sources'])}
    from .search_coverage import search_coverage, discovery_health
    coverage['search_coverage'] = search_coverage(REPO, definitions)
    coverage['discovery_health'] = discovery_health(REPO)
    coverage['gaps'] = collection_gaps(definitions, statuses)
    if user is not None:
        preferences = REPO.get_region_preferences(user['id'])
        coverage['gaps'].extend(missing_source_coverage(preferences, definitions))
    progress_fields = ('from_date', 'to_date', 'window_start', 'window_end', 'start_date', 'end_date', 'windows_completed',
                       'windows_total', 'complete', 'last_checked_at', 'last_status')
    for source in coverage['sources']:
        if source['backfill'] is not None:
            source['backfill'] = {key: value for key, value in source['backfill'].items() if key in progress_fields}
    return coverage


def optional_user(request):
    if request is None:
        return None
    token = request.cookies.get('dentro_session', '')
    return REPO.session_user(token) if token else None


def collection_gaps(definitions, statuses):
    from collectors.progress import collection_complete
    latest = {item['source_id']: item['last_attempt'] for item in statuses}
    retrying = {item['source_id'] for item in statuses if item.get('document_retries')}
    gaps = []
    for item in definitions:
        attempt = latest.get(item['id'])
        if attempt is None:
            status, limitation = 'pending', 'Aguardando a primeira coleta desta fonte.'
        elif item['id'] in retrying or not collection_complete(attempt):
            status = 'failed' if attempt['status'] == 'failed' or attempt.get('listing_status') == 'failed' else 'partial'
            limitation = (attempt['limitation'] if status == 'failed' and 'limitation' in attempt else
                          'Páginas ou documentos pendentes serão retomados automaticamente; a coleta ainda não terminou.')
        else:
            continue
        gaps.append({'source_id': item['id'], 'label': item['label'], 'status': status, 'limitation': limitation})
    return gaps


def missing_source_coverage(preferences, definitions):
    from collectors.registry import applicable_branch
    gaps = []
    for scope in preferences['scopes']:
        regions = ([{'state': None, 'municipality_id': None}] if scope == 'federal' else
                   [{'state': state['code'], 'municipality_id': None} for state in preferences['states']]
                   if scope == 'state' else [{'state': state['code'], 'municipality_id': city['id']}
                   for state in preferences['states'] for city in state['cities']])
        for region in regions:
            for branch in preferences['branches']:
                if not applicable_branch(scope, branch):
                    continue
                covered = any(source['jurisdiction'] == scope and source['branch'] == branch
                              and all(source['geography'].get(key) == value for key, value in region.items())
                              and source['role'] == 'gazette' for source in definitions)
                if not covered:
                    identity = ':'.join(str(value) for value in (scope, branch, *region.values()) if value)
                    gaps.append({'source_id': 'missing:' + identity, 'label': identity, 'status': 'missing',
                                 'limitation': 'Nenhum canal oficial de publicação confirmado para esta esfera, grupo de órgãos e região. O canal pode ser um diário compartilhado ou próprio da instituição.'})
    return gaps


@app.get('/api/catalog/{opportunity_id}')
def catalog_item(opportunity_id: str):
    with replay_read_lock(REPO) as db:
        return _catalog_item_guarded(opportunity_id, db)


def _catalog_item_guarded(opportunity_id, db):
    opportunity_id = REPO.canonical_opportunity_id(opportunity_id)
    require_replay_current(opportunity_id, db)
    item = next(iter(catalog_items(REPO, opportunity_id)), None)
    if item is None:
        raise HTTPException(status_code=404, detail='Concurso não encontrado.')
    item['lifecycle'] = refresh_lifecycle(item)
    item['catalog_eligibility'] = catalog_eligibility(item)
    item['profile_analysis_allowed'] = item['catalog_eligibility']['eligible']
    require_replay_current(opportunity_id, db)
    return item


@app.get('/api/catalog/{opportunity_id}/documents')
def catalog_documents(opportunity_id: str):
    revision = replay_revision(opportunity_id)
    opportunity = catalog_item(opportunity_id)
    if (opportunity.get('details') or {}).get('ingestion_version') == 2:
        from .ingestion_workspace_text import workspace_chat_documents
        context = workspace_chat_documents(REPO, opportunity['details']['workspace_id'])
        with replay_read_lock(REPO) as db:
            require_same_replay_revision(db, revision)
            require_replay_current(opportunity_id, db)
            return {'items': document_metadata(context['documents']), 'partial': context['partial'],
                    'evidence_revision': hashlib.sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()}
    documents = official_documents(REPO.opportunity_observations(opportunity_id), focus=opportunity)
    documents = [refresh_pdf_text(document, repo=REPO) for document in documents]
    items = document_metadata(documents)
    with replay_read_lock(REPO) as db:
        require_same_replay_revision(db, revision)
        require_replay_current(opportunity_id, db)
        return {'items': items, 'evidence_revision': hashlib.sha256(json.dumps(documents, sort_keys=True).encode()).hexdigest()}


@app.post('/api/auth/login')
def login(body: Login, response: Response):
    token = REPO.login(body.username, body.password)
    if not token:
        raise HTTPException(status_code=401, detail='Credenciais inválidas.')
    response.set_cookie('dentro_session', token, max_age=86400, httponly=True,
                        secure=SECURE_COOKIE, samesite='none' if SECURE_COOKIE else 'lax', path='/')
    return {'username': body.username}


@app.post('/api/auth/development')
def development_login(response: Response):
    if os.environ.get('DENTRO_AUTO_ADMIN', '0') != '1' or not BOOTSTRAP_PASSWORD:
        raise HTTPException(status_code=404, detail='Acesso automático desativado.')
    return login(Login(username='admin', password=BOOTSTRAP_PASSWORD), response)


@app.get('/api/auth/me')
def me(request: Request):
    return {'username': current_user(request)['username']}


@app.post('/api/auth/logout')
def logout(request: Request, response: Response):
    token = request.cookies.get('dentro_session', '')
    if token:
        REPO.logout(token)
    response.delete_cookie('dentro_session', path='/')
    return {'ok': True}


@app.get('/api/profile')
def profile(request: Request):
    return {'profile_text': REPO.get_profile(current_user(request)['id'])}


@app.put('/api/profile')
def update_profile(body: Profile, request: Request):
    REPO.set_profile(current_user(request)['id'], body.profile_text)
    return {'profile_text': body.profile_text}


@app.get('/api/saved')
def saved(request: Request):
    return {'items': REPO.saved(current_user(request)['id'])}


@app.get('/api/regions/states')
def region_states():
    try:
        return {'items': REGION_DIRECTORY.states()}
    except (OSError, RegionDirectoryError) as exc:
        raise HTTPException(status_code=503, detail='O diretório do IBGE está indisponível. Tente novamente.') from exc


@app.get('/api/regions/states/{state_code}/cities')
def region_cities(state_code: str):
    try:
        return {'items': REGION_DIRECTORY.cities(state_code)}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (OSError, RegionDirectoryError) as exc:
        raise HTTPException(status_code=503, detail='O diretório do IBGE está indisponível. Tente novamente.') from exc


@app.get('/api/preferences/regions')
def get_region_preferences(request: Request):
    return REPO.get_region_preferences(current_user(request)['id'])


@app.get('/api/reference/research')
def get_research_reference(request: Request):
    current_user(request)
    try:
        return research_terms(REPO)
    except RegistryNotInitialized as exc:
        raise HTTPException(status_code=503, detail='O registro de fontes ainda não foi inicializado.') from exc


@app.get('/api/reference/sources')
def get_source_reference(request: Request):
    preferences = REPO.get_region_preferences(current_user(request)['id'])
    try:
        return SourceRegistry(REPO).directory(preferences)
    except RegistryNotInitialized as exc:
        raise HTTPException(status_code=503, detail='O registro de fontes ainda não foi inicializado.') from exc


@app.put('/api/preferences/regions')
def update_region_preferences(body: RegionPreferences, request: Request):
    user = current_user(request)
    try:
        vocabulary = research_terms(REPO)
        canonical = REGION_DIRECTORY.preferences({**body.model_dump(),
            'search_terms': vocabulary['search_terms'], 'role_terms': vocabulary['role_terms']})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (OSError, RegionDirectoryError) as exc:
        raise HTTPException(status_code=503, detail='O diretório do IBGE está indisponível. Tente novamente.') from exc
    saved = REPO.set_region_preferences(user['id'], canonical)
    request_research(REPO, user['id'], force=True)
    return saved


@app.get('/api/preferences/sources')
def get_source_preferences(request: Request):
    return {'items': REPO.get_collection_sources(current_user(request)['id'])}


@app.put('/api/preferences/sources')
def update_source_preferences(body: SourcePreferences, request: Request):
    try:
        return {'items': REPO.set_collection_sources(current_user(request)['id'], body.items)}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post('/api/saved')
def save(body: SaveTarget, request: Request):
    user = current_user(request)
    require_profile_opportunity(body.opportunity_id)
    if not REPO.save(user['id'], body.opportunity_id):
        raise HTTPException(status_code=404, detail='Concurso não encontrado.')
    return {'ok': True}


def require_replay_current(identity, connection=None):
    if identity in pending_replay_workspaces(REPO, [identity], connection=connection):
        raise HTTPException(409, 'As publicações deste concurso estão sendo revalidadas. Tente novamente após a atualização.')


def replay_revision(identity=None):
    # The global monotonic revision catches even a replay that starts and finishes between two checks.
    with replay_read_lock(REPO) as db:
        if identity is not None:
            require_replay_current(identity, db)
        return db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]


def require_same_replay_revision(db, revision):
    current = db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
    if current != revision:
        raise HTTPException(409, 'As evidências mudaram durante a consulta. Tente novamente.')


def require_profile_opportunity(opportunity_id):
    with replay_read_lock(REPO) as db:
        canonical_id = REPO.canonical_opportunity_id(opportunity_id)
        require_replay_current(canonical_id, db)
        item = next((record for record in catalog_items(REPO, canonical_id) if record['id'] == canonical_id), None)
        if item is None:
            raise HTTPException(status_code=404, detail='Concurso não encontrado.')
        if not catalog_eligibility(item)['eligible']:
            raise HTTPException(status_code=409, detail='Este concurso não tem inscrições futuras ou abertas confirmadas. Os dados oficiais e o chatbot continuam disponíveis.')
        return item


@app.delete('/api/saved/{opportunity_id}')
def unsave(opportunity_id: str, request: Request):
    REPO.unsave(current_user(request)['id'], opportunity_id)
    return {'ok': True}


@app.get('/api/documents')
def documents(request: Request):
    return {'items': [{'id': doc['id'], 'title': doc['title'],
                       'extracted_pages': len(doc['pages']), 'status': doc['extraction_status']}
                      for doc in REPO.documents(current_user(request)['id'])]}


@app.post('/api/documents', status_code=201)
async def upload_document(request: Request):
    user = current_user(request)
    if request.headers.get('content-type', '').split(';')[0] != 'application/pdf':
        raise HTTPException(status_code=415, detail='Envie um PDF como application/pdf.')
    title = unquote(request.headers.get('x-document-title', '')).strip()
    if not title or len(title) > 200:
        raise HTTPException(status_code=422, detail='Informe um título de até 200 caracteres.')
    chunks = bytearray()
    async for chunk in request.stream():
        chunks.extend(chunk)
        if len(chunks) > 25 * 1024 * 1024:
            raise HTTPException(status_code=413, detail='PDF excede 25 MiB.')
    if not chunks.startswith(b'%PDF-'):
        raise HTTPException(status_code=422, detail='O arquivo não tem cabeçalho PDF válido.')
    document_id = secrets.token_hex(16)
    folder = DATA_DIR / 'private-documents' / str(user['id'])
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / f'{document_id}.pdf'
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'wb') as output:
        output.write(chunks)
    REPO.add_document(user['id'], document_id, title, str(path))
    return {'id': document_id, 'title': title, 'extracted_pages': 0, 'status': 'awaiting_extraction'}


@app.post('/api/documents/{document_id}/extract')
def extract_document(document_id: str, request: Request):
    user = current_user(request)
    path = REPO.document_path(user['id'], document_id)
    if path is None:
        raise HTTPException(status_code=404, detail='Documento não encontrado.')
    try:
        status, pages = extract_pdf(path)
    except ExtractionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    REPO.set_pages(user['id'], document_id, pages, status)
    return {'id': document_id, 'status': status, 'extracted_pages': len(pages)}


@app.delete('/api/documents/{document_id}')
def delete_document(document_id: str, request: Request):
    user = current_user(request)
    path = REPO.document_path(user['id'], document_id)
    if path is None:
        raise HTTPException(status_code=404, detail='Documento não encontrado.')
    Path(path).unlink(missing_ok=True)
    REPO.delete_document(user['id'], document_id)
    return {'ok': True}


@app.post('/api/chat')
def chat(body: ChatRequest, request: Request):
    user = current_user(request)
    if os.environ.get('DENTRO_AGENT_ENABLED', '1') != '1':
        raise HTTPException(503, 'Assistente pausado. O sistema está processando documentos somente com CPU.')
    if body.opportunity_id and body.workspace_id:
        raise HTTPException(422, 'Selecione apenas um concurso para a conversa.')
    replay_revision = None
    if body.opportunity_id or body.workspace_id:
        with replay_read_lock(REPO) as db:
            require_replay_current(body.opportunity_id or body.workspace_id, db)
            replay_revision = db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
    published_workspace = None
    if body.opportunity_id:
        canonical = REPO.canonical_opportunity_id(body.opportunity_id)
        candidate = next(iter(catalog_items(REPO, canonical)), None)
        if candidate is not None and (candidate.get('details') or {}).get('ingestion_version') == 2:
            if not region_match(candidate, REPO.get_region_preferences(user['id']))['matches'] and canonical not in REPO.saved(user['id']):
                raise HTTPException(404, 'Concurso fora da sua pesquisa e dos seus concursos acompanhados.')
            if body.include_profile:
                require_profile_opportunity(canonical)
            published_workspace = candidate
            body = ChatRequest(question=body.question, document_ids=body.document_ids, include_profile=body.include_profile,
                workspace_id=candidate['details']['workspace_id'], official_document_ids=body.official_document_ids)
    owned = REPO.documents(user['id'])
    selected = [doc for doc in owned if doc['id'] in body.document_ids]
    if len(selected) != len(set(body.document_ids)):
        raise HTTPException(status_code=404, detail='Documento não encontrado.')
    official_sources = {}
    context_notice = None
    opportunity = None
    contest_facts = None
    if body.workspace_id:
        from .ingestion_workspace_text import verify_workspace_evidence, workspace_chat_documents
        from .ingestion_routes import RouteChanged
        from .workspace_views import preliminary_workspaces
        if body.include_profile and published_workspace is None:
            raise HTTPException(403, 'A análise de perfil exige concurso com elegibilidade confirmada.')
        retained = published_workspace is not None and published_workspace['id'] in REPO.saved(user['id'])
        result = preliminary_workspaces(REPO, REPO.get_region_preferences(user['id']), identity=body.workspace_id, retained=retained)
        if not result['items']:
            raise HTTPException(404, 'Concurso em verificação não encontrado.')
        opportunity = result['items'][0]
        if opportunity.get('ingestion_version') != 2:
            raise HTTPException(404, 'Texto da descoberta ainda não está disponível neste fluxo.')
        try:
            verify_workspace_evidence(REPO, opportunity)
        except (RouteChanged, ValueError, OSError):
            raise HTTPException(409, 'A evidência oficial deste concurso precisa ser verificada novamente.') from None
        context = workspace_chat_documents(REPO, body.workspace_id)
        official = context['documents']
        if body.official_document_ids is not None:
            available = {document['id'] for document in official}
            if not set(body.official_document_ids).issubset(available):
                raise HTTPException(404, 'Documento oficial não pertence a este concurso.')
            official = [document for document in official if document['id'] in body.official_document_ids]
        selected.extend(document for document in official if document['pages'])
        selected.append(contest_context(opportunity, official))
        official_sources = {document['id']: document['url'] for document in official}
        official_sources['contest-' + opportunity['id']] = opportunity['source_url']
        contest_facts = published_workspace if published_workspace is not None else {'institution': opportunity.get('institution') or 'órgão ainda não confirmado', 'role_status': 'unconfirmed'}
        context_notice = (('A conversa usa apenas o texto oficial verificado disponível; ' if published_workspace is not None
                          else 'Este concurso está em verificação. A conversa usa apenas o texto oficial verificado disponível; ')
                          + ('há conteúdo adicional, não autorizado ou ainda em processamento.' if context['partial'] or not any(document['pages'] for document in official)
                             else 'outras informações ainda podem estar ausentes.'))
    if body.opportunity_id:
        canonical_id = REPO.canonical_opportunity_id(body.opportunity_id)
        opportunity = next((item for item in REPO.catalog() if item['id'] == canonical_id), None)
        if opportunity is None:
            raise HTTPException(status_code=404, detail='Concurso não encontrado.')
        contest_facts = opportunity
        if body.include_profile:
            require_profile_opportunity(canonical_id)
        official = official_documents(REPO.opportunity_observations(body.opportunity_id), focus=opportunity)
        if body.official_document_ids is not None:
            available = {document['id'] for document in official}
            if not set(body.official_document_ids).issubset(available):
                raise HTTPException(status_code=404, detail='Documento oficial não pertence a este concurso.')
            official = [document for document in official if document['id'] in body.official_document_ids]
        try:
            official = [refresh_pdf_text(document, repo=REPO) for document in official]
        except (OSError, ValueError, ExtractionError) as error:
            raise HTTPException(status_code=503, detail='Não foi possível atualizar a extração do PDF oficial.') from error
        selected.extend(document for document in official if document.get('pages'))
        selected.append(contest_context(opportunity, official))
        official_sources = {document['id']: document['url'] for document in official}
        official_sources['contest-' + opportunity['id']] = opportunity['source_url']
        if not any(document.get('pages') for document in official):
            context_notice = 'Os documentos oficiais selecionados ainda não possuem texto extraído.'
        elif any(document.get('status') in ('needs_ocr', 'extracted_partial', 'waiting_vision', 'quarantined') for document in official):
            context_notice = 'Há páginas com leitura incompleta. A resposta usa somente o texto validado disponível. Confira em cada documento se a extração continua ou aguarda recuperação.'
    profile_text = REPO.get_profile(user['id'])
    if body.include_profile and profile_text:
        selected.append({'id': 'profile', 'title': 'Perfil privado',
                         'pages': [{'page': 1, 'text': profile_text}]})
    try:
        result = answer_question(body.question, selected,
                                 ollama_url=os.environ.get('DENTRO_OLLAMA_URL', 'http://localhost:11434'),
                                 model=os.environ.get('DENTRO_OLLAMA_MODEL', 'qwen3:30b-a3b'),
                                 contest_facts=contest_facts)
        if body.workspace_id:
            from .ingestion_workspace_text import workspace_documents_current
            retained = published_workspace is not None and published_workspace['id'] in REPO.saved(user['id'])
            current = preliminary_workspaces(REPO, REPO.get_region_preferences(user['id']), identity=body.workspace_id, retained=retained)
            if not current['items']:
                raise HTTPException(409, 'Sua pesquisa mudou durante a resposta. Atualize o concurso e tente novamente.')
            if (current['items'][0].get('identity_evidence') != opportunity.get('identity_evidence')
                    or contest_context(current['items'][0], official)['pages'][0]['text'] != contest_context(opportunity, official)['pages'][0]['text']):
                raise HTTPException(409, 'Os dados do concurso mudaram durante a resposta. Tente novamente.')
            try:
                verify_workspace_evidence(REPO, current['items'][0])
                if not workspace_documents_current(REPO, body.workspace_id, official):
                    raise HTTPException(409, 'As evidências oficiais mudaram durante a resposta. Tente novamente.')
            except (RouteChanged, ValueError, OSError):
                raise HTTPException(409, 'A evidência oficial mudou durante a resposta. Tente novamente.') from None
            if not set(body.document_ids).issubset({document['id'] for document in REPO.documents(user['id'])}):
                raise HTTPException(409, 'Seus materiais selecionados mudaram durante a resposta. Tente novamente.')
            if body.include_profile and published_workspace is not None:
                require_profile_opportunity(published_workspace['id'])
        for citation in result['citations']:
            if citation['document_id'] in official_sources:
                citation['source_url'] = official_sources[citation['document_id']]
        result['context_notice'] = context_notice
        if body.opportunity_id or body.workspace_id:
            with replay_read_lock(REPO) as db:
                require_replay_current(body.opportunity_id or body.workspace_id, db)
                if body.opportunity_id:
                    from .observation_consumers import consumer_current
                    if not consumer_current(db, canonical_id, revision=opportunity.get('revision')):
                        raise HTTPException(409, 'As evidências oficiais mudaram durante a resposta. Tente novamente.')
                    selected_ids = {document['id'] for document in official}
                    latest = official_documents(REPO.opportunity_observations(canonical_id), focus=opportunity)
                    refreshed = [refresh_pdf_text(document, repo=REPO) for document in latest if document['id'] in selected_ids]
                    if refreshed != official:
                        raise HTTPException(409, 'Os documentos oficiais mudaram durante a resposta. Tente novamente.')
                current_revision = db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
                if current_revision != replay_revision:
                    raise HTTPException(409, 'As evidências mudaram durante a resposta. Tente novamente.')
                if published_workspace is not None:
                    current_catalog = next(iter(catalog_items(REPO, published_workspace['id'])), None)
                    if current_catalog != published_workspace:
                        raise HTTPException(409, 'Os dados do concurso mudaram durante a resposta. Tente novamente.')
        return result
    except AssistantError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def admin_user(request: Request) -> dict:
    user = current_user(request)
    if user['role'] != 'admin':
        raise HTTPException(status_code=403, detail='Acesso restrito a administradores.')
    return user


@app.get('/api/admin/source-runs')
def source_runs(request: Request):
    admin_user(request)
    return {'items': REPO.source_runs()}


@app.get('/api/admin/source-runs/{run_id}/inventory')
def source_inventory(run_id: int, request: Request):
    admin_user(request)
    if run_id < 1:
        raise HTTPException(status_code=422, detail='Identificador da coleta inválido.')
    with REPO.connection() as db:
        row = db.execute('SELECT payload FROM collection_manifests WHERE run_id=?', (run_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail='Esta coleta ainda não possui inventário persistido.')
    return json.loads(row['payload'])


@app.get('/api/admin/sources')
def source_definitions(request: Request):
    user = admin_user(request)
    return {'items': configured_targets(REPO, user['id'])}


@app.get('/api/admin/registry/pending')
def pending_registry_sources(request: Request):
    admin_user(request)
    return {'items': SourceRegistry(REPO).pending()}


@app.get('/api/admin/registry')
def registry_review_page(request: Request, authority: str = 'pending', validation: str = 'all', after: str | None = None, q: str = ''):
    admin_user(request)
    try:
        return review_page(REPO, authority, validation, after, q)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get('/api/admin/registry/{source_id}/evidence')
def registry_evidence(source_id: str, key: str, request: Request):
    admin_user(request)
    entry = SourceRegistry(REPO).get(source_id)
    if entry is None:
        raise HTTPException(status_code=404, detail='Fonte não encontrada.')
    validation = entry.get('protocol_validation', {})
    proof = entry.get('discovery_evidence', {}).get('official_link', {})
    allowed = {item.get('archive_key') for item in validation.get('pages', []) + validation.get('samples', [])}
    allowed.update([validation.get('listing_archive'), proof.get('archive_key'),
                    entry.get('agent_assessment', {}).get('evidence', {}).get('archive_key')])
    repair = entry.get('automatic_repair', {})
    allowed.update(item.get('archive_key') for item in repair.get('pages', []))
    for attempt in repair.get('attempts', []):
        checked = attempt.get('validation', {})
        allowed.update(item.get('archive_key') for item in checked.get('pages', []) + checked.get('samples', []))
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(DATA_DIR / 'source-archive'))).resolve()
    target = (root / key).resolve()
    if key not in allowed or not target.is_relative_to(root):
        raise HTTPException(status_code=404, detail='Evidência não vinculada a esta fonte.')
    try:
        body = target.read_bytes()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail='Arquivo de evidência indisponível.') from exc
    if body.startswith(b'%PDF-'):
        return Response(body, media_type='application/pdf', headers={'Content-Disposition': 'inline', 'X-Content-Type-Options': 'nosniff'})
    from collectors.document_html import DocumentHTML
    parser = DocumentHTML()
    parser.feed(body.decode('utf-8', errors='replace'))
    return Response(''.join(parser.parts), media_type='text/plain', headers={'X-Content-Type-Options': 'nosniff'})


@app.post('/api/admin/registry/{source_id}/decision')
def decide_registry_source(source_id: str, body: SourceDecision, request: Request):
    user = admin_user(request)
    try:
        return decide_source(REPO, source_id, body.expected_revision, body.model_dump(), user)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ReviewConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post('/api/admin/registry/{source_id}/revalidate', status_code=202)
def revalidate_registry_source(source_id: str, request: Request):
    admin_user(request)
    entry = SourceRegistry(REPO).get(source_id)
    if entry is None or entry['authority_status'] == 'rejected':
        raise HTTPException(status_code=404, detail='Fonte não disponível para verificação.')
    queue = JobQueue(REPO)
    key, payload = 'source_validation:' + source_id, {'source_id': source_id}
    previous = queue.get(key)
    if previous and previous['state'] == 'dead':
        queue.retry(previous['id'])
    queue.enqueue('source_validation', key, payload, priority=100)
    queue.promote(key, payload)
    return {'queued': True, 'message': 'Teste solicitado ao trabalhador de validação. Use Atualizar lista para consultar o resultado.'}


@app.put('/api/admin/registry/{source_id}')
def review_registry_source(source_id: str, body: RegistryUpdate, request: Request):
    admin_user(request)
    registry = SourceRegistry(REPO)
    if registry.get(source_id) is None:
        raise HTTPException(status_code=404, detail='Fonte não encontrada.')
    if body.entry.get('id') != source_id:
        raise HTTPException(status_code=422, detail='Identidade da fonte divergente.')
    try:
        registry.revise(body.entry, body.expected_revision, 'admin_review')
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return registry.get(source_id)


@app.get('/api/admin/jobs')
def worker_jobs(request: Request):
    admin_user(request)
    queue = JobQueue(REPO)
    return {'items': queue.list(), 'summary': queue.summary()}


@app.get('/api/admin/document-processing')
def document_processing_status(request: Request, state: Literal['quarantined', 'waiting_vision', 'processing', 'validated'] = 'quarantined'):
    """Expose retained-document diagnostics without page contents or private study files."""
    admin_user(request)
    from .document_status import processing_documents
    return {'items': processing_documents(REPO, state)}


@app.get('/api/admin/discovery')
def discovery_progress(request: Request):
    admin_user(request)
    registry = DiscoveryRegistry(REPO)
    return {'summary': registry.summary(), 'items': registry.page()}


@app.post('/api/admin/discovery/{target_id}/retry', status_code=202)
def retry_discovery(target_id: str, request: Request):
    admin_user(request)
    if not DiscoveryRegistry(REPO).retry(target_id):
        raise HTTPException(status_code=404, detail='Alvo de descoberta não encontrado.')
    queue = JobQueue(REPO)
    previous = queue.get('discovery:' + target_id)
    if previous and previous['state'] == 'dead':
        queue.retry(previous['id'])
    payload = {'target_id': target_id}
    queue.enqueue('discovery', 'discovery:' + target_id, payload, priority=100)
    queue.promote('discovery:' + target_id, payload)
    return {'queued': True}


@app.post('/api/admin/jobs/{job_id}/retry')
def retry_worker_job(job_id: str, request: Request):
    admin_user(request)
    if not JobQueue(REPO).retry(job_id):
        raise HTTPException(status_code=409, detail='Somente trabalhos esgotados podem ser retomados.')
    return {'queued': True}


@app.get('/api/admin/source-status')
def source_status(request: Request):
    admin_user(request)
    return {'items': REPO.source_status()}


@app.get('/api/admin/source-changes')
def source_changes(request: Request):
    admin_user(request)
    return {'items': REPO.source_changes()}


@app.get('/api/admin/observations')
def observations(request: Request, run_id: int | None = None, before_id: int | None = None, limit: int = 100):
    admin_user(request)
    try:
        return observation_page(REPO, before_id=before_id, limit=limit, run_id=run_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail='Cursor ou limite de publicações inválido.') from exc


@app.get('/api/admin/opportunities')
def review_targets(request: Request):
    admin_user(request)
    return {'items': REPO.review_targets()}


@app.post('/api/admin/refresh', status_code=202)
def refresh(body: RefreshRequest, request: Request):
    user = admin_user(request)
    if body.source_id not in {item['id'] for item in configured_targets(REPO, user['id'])}:
        raise HTTPException(status_code=422, detail='Fonte desconhecida.')
    REPO.queue_collection_refresh(user['id'], [body.source_id])
    queue = JobQueue(REPO)
    key = 'collection:' + body.source_id
    payload = {'source_id': body.source_id, 'mode': 'daily', 'lookback_days': body.lookback_days}
    previous = queue.get(key)
    if previous and previous['state'] == 'dead':
        queue.retry(previous['id'])
    queue.enqueue('collection', key, payload, priority=100)
    queue.promote(key, payload)
    return {'queued': True, 'limitation': 'Verificação enfileirada; acompanhe o histórico de coletas.'}


@app.post('/api/collection/refresh', status_code=202)
def refresh_configured_regions(request: Request):
    user = current_user(request)
    sources = configured_targets(REPO, user['id'])
    if not REPO.get_region_preferences(user['id'])['configured']:
        raise HTTPException(status_code=422, detail='Selecione as esferas, poderes e localidades antes de buscar.')
    request_research(REPO, user['id'], force=True)
    if sources:
        REPO.queue_collection_refresh(user['id'], [item['id'] for item in sources])
    return {'queued': True, 'source_count': len(sources)}


@app.get('/api/collection/status')
def account_research_status(request: Request):
    return research_status(REPO, current_user(request)['id'])


@app.get('/api/collection/inventory/relationships')
def inventory_relationships(request: Request, institution_id: str, gazette_cursor: str | None = None,
                            organizer_cursor: str | None = None):
    """Inspect current publisher evidence for an institution in the account's scope."""
    user = current_user(request)
    preferences = REPO.get_region_preferences(user['id'])
    try:
        entry = SourceRegistry(REPO).get(institution_id)
    except ValueError as error:
        raise HTTPException(status_code=422, detail='Identificador de instituição inválido.') from error
    from .ingestion_inventory_ledger import _matches
    scope = ({**entry['geography'], 'jurisdiction': entry['jurisdiction'], 'branch': entry['branch']}
             if entry is not None else {})
    if not preferences['configured'] or entry is None or entry['kind'] != 'institution' or not _matches(scope, preferences):
        raise HTTPException(status_code=404, detail='Instituição fora da pesquisa configurada.')
    from .ingestion_inventory_relationships import publisher_relationships
    try:
        return publisher_relationships(REPO, institution_id, gazette_cursor, organizer_cursor)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get('/api/collection/inventory/{target_id}/institutions')
def inventory_directory_page(request: Request, target_id: str, cursor: str | None = None, limit: int = 200):
    """Read one bounded directory page using the account's saved scope."""
    from .ingestion_inventory_pagination import directory_inventory_page
    preferences = REPO.get_region_preferences(current_user(request)['id'])
    try:
        return directory_inventory_page(REPO, preferences, target_id, cursor, limit)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        stale = 'changed' in str(error) or cursor is not None and 'not current' in str(error)
        raise HTTPException(status_code=409 if stale else 422, detail=str(error)) from error


@app.post('/api/admin/snapshot')
def snapshot(request: Request):
    admin_user(request)
    try:
        result = request_snapshot(REPO, SNAPSHOT_PATH)
    except OSError as exc:
        raise HTTPException(status_code=503, detail='Não foi possível gerar o snapshot.') from exc
    return {'last_published_at': result['last_published_at'], 'item_count': len(result['items']),
            'catalog_pending': result.get('catalog_pending', False)}


@app.post('/api/admin/history', status_code=202)
def fetch_exam_history(body: HistoryRequest, request: Request):
    user = admin_user(request)
    canonical_id = REPO.canonical_opportunity_id(body.opportunity_id)
    item = require_profile_opportunity(canonical_id)
    if canonical_id not in REPO.saved(user['id']):
        raise HTTPException(status_code=403, detail='Acompanhe este concurso antes de solicitar a análise histórica.')
    research = history_research(REPO, item, user['id'])
    if research is None:
        raise HTTPException(status_code=409, detail='Configure a pesquisa e uma fonte ativa vinculada ao concurso antes de buscar o histórico.')
    queue = JobQueue(REPO)
    key = 'history-request:' + str(user['id']) + ':' + canonical_id
    previous = queue.get(key)
    if previous and previous['state'] == 'dead':
        queue.retry(previous['id'])
    queue.enqueue('history', key, {'opportunity_id': canonical_id, 'owner_id': user['id']}, priority=100)
    return {'queued': True, 'limitation': 'Busca de provas enfileirada; os documentos aparecerão após a coleta.'}


@app.post('/api/admin/review', status_code=201)
def review(body: ReviewRequest, request: Request, response: Response):
    admin_user(request)
    from .ingestion_replay_guard import replay_review_allowed
    with replay_read_lock(REPO) as db:
        if not replay_review_allowed(db):
            raise HTTPException(409, 'Revisões estão indisponíveis enquanto publicações são revalidadas.')
        replay_revision = db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
    observation = REPO.observation(body.observation_id)
    if observation is None:
        raise HTTPException(status_code=404, detail='Observação não encontrada.')
    if body.opportunity_id and REPO.opportunity(body.opportunity_id) is None:
        raise HTTPException(status_code=404, detail='Concurso não encontrado.')
    allowed_urls = {observation['url']}
    if observation.get('workbook_url'):
        allowed_urls.add(observation['workbook_url'])
    allowed_urls.update(document['url'] for document in observation.get('documents', []))
    evidence_url = body.evidence_document_url or observation['url']
    if evidence_url not in allowed_urls:
        raise HTTPException(status_code=422, detail='A fonte não pertence à observação selecionada.')
    details = (REPO.opportunity(body.opportunity_id).get('details') if body.opportunity_id
               else observation.get('assessment', {}).get('details'))
    if body.jurisdiction in ('state', 'municipal'):
        if body.state_code is None or body.jurisdiction == 'municipal' and body.municipality_id is None:
            raise HTTPException(status_code=422, detail='Informe o estado e, na esfera municipal, o código IBGE da cidade.')
        try:
            selected = REGION_DIRECTORY.preferences({'scopes': [body.jurisdiction], 'states': [
                {'code': body.state_code, 'cities': [{'id': body.municipality_id}] if body.municipality_id else []}]},
                require_research=False)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except (OSError, RegionDirectoryError) as exc:
            raise HTTPException(status_code=503, detail='Não foi possível verificar a região no IBGE.') from exc
        details = {**(details if details is not None else {}), 'geography': {
            'jurisdiction': body.jurisdiction, 'state': selected['states'][0]['code'],
            'municipality_id': body.municipality_id}}
    item = Opportunity(id=body.opportunity_id or secrets.token_hex(16), title=body.title, institution=body.institution,
                       jurisdiction=body.jurisdiction, status=body.status, role_status=body.role_status,
                       workplace=body.workplace, regime=body.regime, selection_kind=body.selection_kind,
                       source_url=evidence_url, observation_id=body.observation_id,
                       registration_deadline=body.registration_deadline.isoformat() if body.registration_deadline else None,
                       details=details)
    if publication_category(item) not in ('confirmed', 'unconfirmed'):
        raise HTTPException(status_code=422, detail='Dados insuficientes ou fora do escopo para publicação.')
    if not REPO.put_reviewed_opportunity(item, expected_revision=body.expected_revision,
                                         review_replay_revision=replay_revision):
        raise HTTPException(status_code=409, detail='A observação já foi publicada ou o concurso foi atualizado; recarregue e revise novamente.')
    try:
        published = request_snapshot(REPO, SNAPSHOT_PATH)
    except RouteChanged as exc:
        raise HTTPException(status_code=409, detail='Revisão salva; aguarde a revalidação das publicações antes de atualizar o catálogo.') from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail='Revisão salva, mas snapshot indisponível; tente gerá-lo novamente.') from exc
    if body.opportunity_id:
        response.status_code = 200
    with replay_read_lock(REPO) as db:
        if not replay_review_allowed(db) or db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0] != replay_revision:
            raise HTTPException(409, 'Revisão salva, mas as evidências mudaram; recarregue antes de continuar.')
        return {**REPO.opportunity(item.id), 'catalog_pending': published.get('catalog_pending', False), 'catalog_included': any(record['id'] == item.id for record in published['items'])}
