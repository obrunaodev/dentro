"""Authorize official preview reads without exposing account routes or settings."""

from functools import lru_cache
import json
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException
from rebuild.accounts.router import object_pairs, response
from rebuild.accounts.security import COOKIE
from rebuild.accounts.store import Denied, identity, profile
from rebuild.accounts.validation import preferences
from rebuild.events.act_snapshots_evidence import UFS


router = APIRouter()
_PILOT_PATH = Path(__file__).with_name('pilot.json')
_POWER_LABELS = {'executive': 'Executivo', 'legislative': 'Legislativo', 'judiciary': 'Judiciário',
                 'independent': 'Instituições independentes'}


@lru_cache(maxsize=1)
def pilot_settings():
    """Read and validate one fixed pilot configuration for matching and display."""
    data = json.loads(_PILOT_PATH.read_text(encoding='utf-8'), object_pairs_hook=object_pairs)
    if (type(data) is not dict or set(data) != {'scopes', 'career'} or type(data['scopes']) is not list
            or not 1 <= len(data['scopes']) <= 3):
        raise ValueError('Invalid pilot catalog configuration')
    career = data['career']
    if type(career) is not dict or set(career) != {'id', 'label', 'description'} or career['id'] != 'ti':
        raise ValueError('Pilot catalog requires a supported evidence-backed career')
    scopes, territories, labels = [], {}, []
    for scope in data['scopes']:
        if type(scope) is not dict or set(scope) != {'level', 'powers', 'label', 'description', 'territories'}:
            raise ValueError('Invalid pilot scope')
        level, areas = scope['level'], scope['territories']
        entry = {'level': level, 'powers': scope['powers']}
        preferences({'scopes': [entry], 'states': areas, 'careers': [career['id']]})
        if not areas or level in territories or any(state['uf'] not in UFS or any(
                not city.startswith(state['uf']) for city in state['cities']) for state in areas):
            raise ValueError('Invalid pilot territory')
        scopes.append(entry)
        territories[level] = areas
        labels.append({**_scope_label(scope), 'powers': [_POWER_LABELS[power] for power in entry['powers']]})
    labels.append(_scope_label(career))
    return {'scopes': scopes, 'careers': [career['id']], 'states': []}, territories, labels


def _scope_label(entry):
    for field in ('label', 'description'):
        value = entry[field]
        if type(value) is not str or not 1 <= len(value) <= 120 or not value.isprintable() or not value.strip():
            raise ValueError('Invalid pilot scope display label')
    return {'label': entry['label'], 'value': entry['description']}


def preview_enabled():
    """Keep official browser previews closed outside the local environment."""
    return os.environ.get('APP_MODE') == 'local' and os.environ.get('ENABLE_OFFICIAL_REFERENCE_PREVIEW') == '1'


def pilot_enabled():
    """Enable unenrolled visitors only for the designated local read-only pilot."""
    return preview_enabled() and os.environ.get('ENABLE_LOCAL_PILOT_CATALOG') == '1'


def require_reference_reader(connection, request):
    """Limit released historical reference records to preview readers."""
    if not pilot_enabled():
        identity(connection, request.cookies.get(COOKIE))


def catalog_preferences(connection, request):
    """Resolve personal settings from a live session or the public pilot scope."""
    token = request.cookies.get(COOKIE)
    if token is not None or not pilot_enabled():
        try:
            return profile(identity(connection, token))['preferences'], None
        except Denied:
            if not pilot_enabled():
                raise
    preferences, territories, _ = pilot_settings()
    return preferences, territories


def official_catalog_scope(connection, request):
    """Authorize the normal visit before applying a request-local national view of public snapshots."""
    saved, territories = catalog_preferences(connection, request)
    values = request.query_params.getlist('abrangencia')
    if not values:
        return saved, territories, 'personal' if territories is None else 'pilot'
    if values != ['brasil']:
        raise HTTPException(status_code=400, detail='Abrangência inválida')
    return {'scopes': [], 'states': [], 'careers': ['ti']}, {}, 'nationwide'


@router.get('/api/catalog/access')
def catalog_access():
    """Tell the shared browser shell which public navigation is available."""
    if pilot_enabled():
        return response({'access': 'pilot', 'scope': pilot_settings()[2]})
    return response({'access': 'account' if preview_enabled() else 'closed'})
