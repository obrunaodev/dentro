"""Evaluate current opportunity phases per evidenced role instead of per shared document."""
from datetime import datetime, time

from .catalog_window import BRAZIL, catalog_window

EVENTS = {'registration_opening', 'registration_deadline', 'finalized', 'cancelled', 'suspended', 'reopening'}
TERMINAL = {'finalized', 'cancelled', 'suspended'}


def currentness(workspace, roles, events, complete_roles=False, now=None):
    """Separate confirmed current opportunities, visible unknowns and retained exclusions."""
    clock = datetime.now(BRAZIL) if now is None else now
    if not isinstance(clock, datetime) or clock.tzinfo is None:
        raise ValueError('Currentness requires an aware clock')
    _validate_inputs(workspace, roles, events, complete_roles)
    global_phase = _role_phase(None, events, clock)
    if global_phase['stage'] in TERMINAL:
        return _decision('excluded', global_phase['stage'], global_phase['stage'], [], global_phase['evidence'])
    original = (_instant(workspace['original_published_at']).date().isoformat()
                if workspace.get('original_published_at') is not None else None)
    window = catalog_window(clock)
    if original is not None and original < window['from_date']:
        return _decision('excluded', 'outside_window', 'original_publication_before_window', [], [])
    if original is not None and original > window['as_of']:
        return _decision('excluded', 'outside_window', 'original_publication_after_clock', [], [])
    if workspace['kind'] == 'authorization':
        if workspace.get('allocation_complete') is True:
            return _decision('excluded', 'authorized', 'authorization_fully_allocated', [], [])
        known = workspace.get('institution_id') is not None and original is not None and workspace.get('scope_verified') is True
        return _decision('active' if known else 'preliminary', 'authorized',
            'official_authorization' if known else 'authorization_scope_or_date_unconfirmed',
            ['it_roles', 'regime', 'workplace'], [])
    if global_phase['stage'] == 'conflict':
        return _decision('preliminary', 'unknown', 'conflicting_official_events', [], global_phase['evidence'])
    if global_phase['stage'] == 'registration_closed' and not _scoped_registration_change(events, clock):
        return _decision('excluded', 'registration_closed', 'global_registration_closed', [], global_phase['evidence'])
    eligible = [role for role in roles if role['is_it'] is True and role['regime'] in ('statutory', 'clt') and role['workplaces']]
    phases = [(role, _role_phase(role, events, clock)) for role in eligible]
    active = [(role, phase) for role, phase in phases if phase['stage'] in ('published', 'registration_open')]
    missing = _missing_fields(workspace, roles, original)
    if active and not missing:
        stage = 'registration_open' if any(phase['stage'] == 'registration_open' for _, phase in active) else 'published'
        result = _decision('active', stage, 'eligible_current_it_role', [], [entry for _, phase in active for entry in phase['evidence']])
        result['role_ids'] = [role['id'] for role, _ in active]
        return result
    if complete_roles and roles and all(role['is_it'] is False for role in roles):
        return _decision('excluded', 'unknown', 'no_it_roles', [], [])
    it_roles = [role for role in roles if role['is_it'] is True]
    if complete_roles and it_roles and all(role['regime'] in ('temporary', 'internship', 'other') for role in it_roles):
        return _decision('excluded', 'unknown', 'unsupported_employment_regime', [], [])
    if phases and len(eligible) == len(it_roles) and complete_roles and all(phase['stage'] in TERMINAL | {'registration_closed'} for _, phase in phases):
        return _decision('excluded', 'registration_closed', 'no_current_it_role', [], [entry for _, phase in phases for entry in phase['evidence']])
    return _decision('preliminary', 'unknown', 'eligibility_or_schedule_unconfirmed', missing or ['current_registration_status'], [])


def _validate_inputs(workspace, roles, events, complete):
    if not isinstance(workspace, dict) or workspace.get('kind') not in ('authorization', 'edition') or type(complete) is not bool:
        raise ValueError('Invalid currentness workspace')
    if not isinstance(roles, list) or not isinstance(events, list) or len(roles) > 10000 or len(events) > 10000:
        raise ValueError('Invalid bounded currentness evidence')
    for role in roles:
        if (not isinstance(role, dict) or not isinstance(role.get('id'), str) or role.get('is_it') not in (True, False, None)
                or type(role.get('is_it')) not in (bool, type(None)) or 'regime' not in role or not isinstance(role.get('workplaces'), list)):
            raise ValueError('Invalid role eligibility evidence')
    if len({role['id'] for role in roles}) != len(roles):
        raise ValueError('Role identities must be unique')
    for event in events:
        if (not isinstance(event, dict) or event.get('type') not in EVENTS or event.get('scope') not in ('all', 'roles', 'blocks', 'unresolved')
                or not isinstance(event.get('subjects'), list) or not isinstance(event.get('evidence'), list) or not event['evidence']):
            raise ValueError('Invalid scoped official event')
        for field in ('effective_at', 'published_at', 'value'):
            value = event.get(field)
            if value is not None:
                _instant(value, closing=event['type'] == 'registration_deadline')
        if event['type'].startswith('registration_') and event.get('value') is None:
            raise ValueError('A registration event requires its evidenced date')
    if workspace.get('original_published_at') is not None:
        _instant(workspace['original_published_at'])


def _instant(value, closing=False):
    if not isinstance(value, str):
        raise ValueError('Official dates must be ISO strings')
    parsed = datetime.fromisoformat(value)
    if len(value) == 10:
        parsed = datetime.combine(parsed.date(), time(23, 59, 59) if closing else time.min, BRAZIL)
    if parsed.tzinfo is None:
        raise ValueError('Official timestamps require their time zone')
    return parsed.astimezone(BRAZIL)


def _applies(event, role):
    if event['scope'] == 'all':
        return True
    if role is None:
        return False
    if event['scope'] == 'roles':
        return role['id'] in event['subjects']
    return event['scope'] == 'blocks' and role.get('block_id') is not None and role['block_id'] in event['subjects']


def _role_phase(role, events, clock):
    if any(event['scope'] == 'unresolved' for event in events):
        return {'stage': 'conflict', 'evidence': [entry for event in events if event['scope'] == 'unresolved' for entry in event['evidence']]}
    applicable = [event for event in events if _applies(event, role)
        and (not (event.get('effective_at') or event.get('published_at'))
             or _instant(event.get('effective_at') or event['published_at']) <= clock)]
    control = [event for event in applicable if event['type'] in TERMINAL | {'reopening'}
               and (not (event.get('effective_at') or event.get('published_at'))
                    or _instant(event.get('effective_at') or event['published_at']) <= clock)]
    ordered = [(event, _instant(event.get('effective_at') or event['published_at']) if event.get('effective_at') or event.get('published_at') else None)
               for event in control]
    undated = [event for event, date in ordered if date is None]
    latest_date = max((date for _, date in ordered if date is not None), default=None)
    latest = [event for event, date in ordered if date == latest_date] if latest_date is not None else undated
    if undated and latest_date is not None or len({event['type'] for event in latest}) > 1 or undated and any(event['type'] == 'reopening' for event in undated):
        return {'stage': 'conflict', 'evidence': [entry for event in control for entry in event['evidence']]}
    if latest and latest[0]['type'] in TERMINAL:
        return {'stage': latest[0]['type'], 'evidence': [entry for event in latest for entry in event['evidence']]}
    if latest:
        applicable = [event for event in applicable if event.get('effective_at') or event.get('published_at')
                      if _instant(event.get('effective_at') or event['published_at']) >= latest_date]
    return _registration_phase(applicable, clock)


def _registration_phase(events, clock):
    values, evidence = {}, []
    for name in ('registration_opening', 'registration_deadline'):
        candidates = [event for event in events if event['type'] == name]
        dates = [_instant(event.get('effective_at') or event['published_at']) for event in candidates
                 if event.get('effective_at') or event.get('published_at')]
        latest = max(dates) if dates else None
        selected = [event for event in candidates if (event.get('effective_at') or event.get('published_at')) is None
                    or latest is None or _instant(event.get('effective_at') or event['published_at']) == latest]
        distinct = {_instant(event['value'], closing=name == 'registration_deadline') for event in selected}
        if len(distinct) > 1:
            return {'stage': 'conflict', 'evidence': [entry for event in selected for entry in event['evidence']]}
        values[name] = next(iter(distinct)) if distinct else None
        evidence.extend(entry for event in selected for entry in event['evidence'])
    opens, closes = values['registration_opening'], values['registration_deadline']
    stage = 'unknown'
    if opens is not None and closes is not None and closes < opens:
        stage = 'conflict'
    elif closes is not None and clock > closes:
        stage = 'registration_closed'
    elif opens is not None and clock < opens:
        stage = 'published'
    elif opens is not None and closes is not None and opens <= clock <= closes:
        stage = 'registration_open'
    return {'stage': stage, 'evidence': evidence}


def _scoped_registration_change(events, clock):
    dates = [_instant(event.get('effective_at') or event['published_at']) for event in events
             if event['scope'] == 'all' and event['type'] == 'registration_deadline'
             and (event.get('effective_at') or event.get('published_at'))
             and _instant(event.get('effective_at') or event['published_at']) <= clock]
    latest = max(dates) if dates else None
    for event in events:
        if event['scope'] not in ('roles', 'blocks') or event['type'] not in ('reopening', 'registration_opening', 'registration_deadline'):
            continue
        date = _instant(event.get('effective_at') or event['published_at']) if event.get('effective_at') or event.get('published_at') else None
        if date is not None and (date > clock or latest is not None and date < latest):
            continue
        if event['type'] == 'registration_deadline' and _instant(event['value'], closing=True) < clock:
            continue
        return True
    return False


def _missing_fields(workspace, roles, original):
    missing = []
    if workspace.get('identity_state') != 'confirmed':
        missing.append('confirmed_edition_identity')
    if original is None:
        missing.append('original_publication_date')
    if not roles or not any(role['is_it'] is True for role in roles):
        missing.append('it_roles')
    it_roles = [role for role in roles if role['is_it'] is True]
    if not any(role['regime'] in ('statutory', 'clt') for role in it_roles):
        missing.append('regime')
    if not any(role['workplaces'] for role in it_roles):
        missing.append('workplace')
    return missing


def _decision(inclusion, stage, reason, unknown, evidence):
    return {'inclusion': inclusion, 'stage': stage, 'reason': reason, 'unknown_fields': unknown,
            'role_ids': [], 'evidence': evidence, 'profile_analysis_allowed': inclusion == 'active'}
