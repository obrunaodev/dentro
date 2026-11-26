"""Bind ordinary reader leads to the same immutable intake queue as typed acts."""

from rebuild.institutions.source import canonical, digest


# Persisted ordinals are foreign keys. New categories must follow this prefix.
TYPED = ('official_acts', 'official_act_availability', 'official_joint_openings',
         'official_organizer_updates', 'official_sinj_followups')
SHARED = 'reader_publications'


def enrolled_target(connection, root_id, day, input_digest, payload, *, lock=False):
    """Resolve authority from the enabled schedule and exact checkpoint inputs."""
    key = digest(canonical(['range', root_id]))
    query = '''SELECT target FROM public.dentro_iaia_source_recheck_schedule
               WHERE schedule_key=%s AND kind='range' AND enabled'''
    row = connection.execute(query + (' FOR SHARE' if lock else ''), (key,)).fetchone()
    if row is None:
        return None
    target = row[0]
    root, url, profile = (target[k] for k in ('root', 'url', 'profile'))
    if (root != payload.get('root') or root['id'] != root_id or url != payload.get('root_url')
            or payload.get('day') != day.isoformat() or profile['adapter'] != payload.get('adapter')
            or digest(canonical([root, url, profile, day.isoformat()])) != input_digest):
        return None
    return target


def prepare(connection, root_id, day, input_digest, payload, *, parent=None, child_profile=None):
    """Attach offsets into original evidence only for an enrolled reader."""
    if SHARED in payload or 'reader_parent' in payload:
        raise ValueError('Reader-supplied intake offsets are not trusted')
    leads = payload.get('publications')
    if leads is not None and not isinstance(leads, list):
        raise ValueError('Reader publications must be a list')
    if not leads:
        return payload
    if enrolled_target(connection, root_id, day, input_digest, payload) is None:
        if parent is None:
            return payload
        from rebuild.listings.reader_lineage import verified_parent

        binding = verified_parent(connection, parent, root_id, day, payload)
        if binding is None:
            return payload
        if digest(canonical([payload['root'], payload['root_url'], child_profile, day.isoformat()])) != input_digest:
            raise ValueError('Derived reader input differs from its verified child plan')
        payload = {**payload, 'reader_parent': binding}
    offsets, seen = [], set()
    for ordinal, lead in enumerate(leads):
        # CIGA's individual PDFs are verified in full. A shared edition may carry
        # unrelated acts on adjacent pages, so its page remains part of the identity.
        identity = lead
        if (isinstance(lead, dict) and lead.get('kind') == 'ciga_original' and lead.get('edition_page') is None
                and lead.get('pdf_kind') in ('publisher_original_pdf', 'publisher_rendered_pdf')
                and type(lead.get('page')) is int and lead['page'] > 0):
            identity = {k:v for k,v in lead.items() if k != 'page'}
        fingerprint = digest(canonical(identity))
        if fingerprint not in seen:
            seen.add(fingerprint)
            offsets.append(ordinal)
    return {**payload, SHARED: offsets}


def publication(payload, offset):
    """Recover a shared lead without duplicating its body in the queue or checkpoint."""
    positions = payload.get(SHARED, ())
    if type(offset) is not int or not 0 <= offset < len(positions):
        raise ValueError('Official reference missing from the checkpoint')
    index = positions[offset]
    leads = payload['publications']
    if type(index) is not int or not 0 <= index < len(leads) or not isinstance(leads[index], dict):
        raise ValueError('Invalid retained reader publication offset')
    return leads[index]


def verified_target(connection, root_id, day, input_digest, payload, *, lock=False):
    """Require the current approved publisher evidence before promoting an ordinary lead."""
    from rebuild.listings.source_url_registry import current

    if 'reader_parent' in payload:
        raise ValueError('Verified directory child requires original-act qualification before publication')
    if lock:
        # The registry writer uses this same fence when replacing a verified URL.
        connection.execute('SELECT pg_advisory_xact_lock_shared(1313093)')
    target = enrolled_target(connection, root_id, day, input_digest, payload, lock=lock)
    if target is None:
        raise ValueError('Source enrollment changed or is disabled')
    scope = target['root']['scope']
    for kind, url, evidence in current(connection, scope):
        if kind == 'diario' and url == target['url']:
            return {**target, 'publisher_evidence': evidence}
    raise ValueError('No current verified Diário for this reader and scope')
