"""Validate complete private preference commands without database or HTTP work."""
import json
from pathlib import Path
import re
import uuid

CAREERS = json.loads(Path(__file__).with_name('careers.json').read_text())


def text(value, maximum, empty=True):
    """Accept bounded Unicode text while rejecting control/surrogate characters."""
    if (not isinstance(value, str) or len(value) > maximum or (not empty and not value.strip())
            or any((ord(c) < 32 and c not in '\n\t') or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise ValueError('Invalid text')
    return value


def login_name(value):
    """Require an unambiguous normalized account login identifier."""
    if not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9_.-]{2,63}', value):
        raise ValueError('Invalid login')
    return value


def unique_list(value, maximum, allowed):
    """Validate a bounded exact enumeration with no duplicate selections."""
    if (type(value) is not list or len(value) > maximum
            or any(type(item) is not str or item not in allowed for item in value)
            or len(set(value)) != len(value)):
        raise ValueError('Invalid selection')
    return value


def scopes(value):
    """Keep jurisdiction and workplace scope explicit and prohibit municipal judiciary."""
    if type(value) is not list or len(value) > 3:
        raise ValueError('Invalid scopes')
    levels = []
    for scope in value:
        if type(scope) is not dict or set(scope) != {'level', 'powers'}:
            raise ValueError('Invalid scope')
        level = scope['level']
        if level not in ('federal', 'state', 'municipal') or level in levels:
            raise ValueError('Invalid scope level')
        powers = ('executive', 'legislative') if level == 'municipal' else ('executive', 'legislative', 'judiciary', 'independent')
        unique_list(scope['powers'], len(powers), powers)
        if not scope['powers']:
            raise ValueError('A selected scope needs a power')
        levels.append(level)
    return value


def preferences(value):
    """Validate three UFs and three cities per UF before resolving sourced identities."""
    if type(value) is not dict or set(value) != {'scopes', 'states', 'careers'}:
        raise ValueError('Invalid preferences')
    scopes(value['scopes'])
    unique_list(value['careers'], len(CAREERS['groups']), {row['id'] for row in CAREERS['groups']})
    if type(value['states']) is not list or len(value['states']) > 3:
        raise ValueError('Select at most three UFs')
    states = set()
    for state in value['states']:
        if (type(state) is not dict or set(state) != {'uf', 'cities'}
                or type(state['uf']) is not str or not re.fullmatch(r'[0-9]{2}', state['uf'])
                or state['uf'] in states):
            raise ValueError('Invalid or duplicate UF')
        states.add(state['uf'])
        unique_list(state['cities'], 3, {city for city in state['cities'] if type(city) is str and re.fullmatch(r'[0-9]{7}', city)} if type(state['cities']) is list else ())
    return value


def command(value):
    """Validate a complete versioned private profile replacement command."""
    if type(value) is not dict or set(value) != {'request_id', 'revision', 'display_name', 'profile_text', 'preferences'}:
        raise ValueError('Invalid profile command')
    if type(value['request_id']) is not str or str(uuid.UUID(value['request_id'])) != value['request_id']:
        raise ValueError('Invalid request ID')
    if type(value['revision']) is not int or not 0 <= value['revision'] < 2**53 - 1:
        raise ValueError('Invalid profile revision')
    text(value['display_name'], 100, empty=False)
    text(value['profile_text'], 8000)
    preferences(value['preferences'])
    return value
