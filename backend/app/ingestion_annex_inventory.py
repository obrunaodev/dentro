"""Inventory separate annex units under their proven parent's existing concurso."""
import json

from .ingestion_annex_index import annex_parent_current
from .ingestion_inventory import _retain_grant, _retain_inventory_item, _schedule_owned_work
from .ingestion_routes import RouteChanged
from .ingestion_storage import identity


def _locator(index, act):
    locator={'resource_key':index['resource_key'], 'raw_revision':index['raw_revision'], 'unit_key':act['unit_key'],
            'start':act['start'], 'end':act['end'], 'page_evidence':act['page_evidence']}
    if 'closing_evidence' in act:locator['closing_evidence']=act['closing_evidence']
    return locator


def retain_annex_inventory(db, repo, context, workspace):
    """Reuse parent admission without opening a second concurso for an annex."""
    unit = context['record'].get('unit_locator')
    if unit is None:
        return []
    parent = repo._json_field(db,'a.payload','annex_relationship','parent_unit_key')
    generation = repo._json_field(db,'a.payload','index_generation')
    current = repo._json_field(db,'i.payload','generation')
    rows = db.execute('''SELECT a.payload AS act,i.id,i.resource_key,i.raw_revision,i.payload AS edition
        FROM gazette_index_acts a JOIN gazette_indexing i ON i.id=a.index_id
        WHERE i.resource_key=? AND i.raw_revision=? AND a.state='confirmed' AND '''+parent+'=? AND '+generation+'='+current+' LIMIT 129',
        (unit['resource_key'],unit['raw_revision'],unit['unit_key'])).fetchall()
    if len(rows) > 128:
        raise ValueError('Annex inventory requires a bounded index scan')
    grants = []
    seen = set()
    for row in rows:
        act, edition = json.loads(row['act']), json.loads(row['edition'])
        if (not act.get('annex_relationship') or act['annex_relationship']['parent_unit_key'] != unit['unit_key']
                or act.get('index_generation') != edition['generation'] or edition['source_id'] != context['source_id']
                or edition['reader_revision'] != context['reader_revision'] or edition['definition'] != context['definition']
                or act['unit_key'] in seen):
            continue
        seen.add(act['unit_key'])
        annex_parent_current(db, dict(row), edition, {key:value for key,value in act.items() if key != 'index_generation'})
        locator = _locator(row, act)
        evidence = {'unit_locator':locator, 'gazette_annex':{'index_id':row['id'],
            'relationship_sha256':identity(act['annex_relationship'])}}
        url = edition['document']['url']
        grant = _retain_grant(db, context, workspace, unit['resource_key'],act['unit_key'],'isolated_act',evidence,url)
        record = {**context['record'], 'title':act['title']}
        _retain_inventory_item(db,workspace,record,unit['resource_key'],act['unit_key'],url,grant)
        _schedule_owned_work(db,repo,context,workspace,unit['resource_key'],act['unit_key'],grant,evidence,'isolated_act',url)
        grants.append(grant)
    return grants


def annex_permission_current(db, grant, proof, context, unit):
    """Require live parent authority, immutable bytes, relationship and selected annex pages."""
    link = proof['evidence']['gazette_annex']
    row = db.execute('''SELECT a.payload AS act,i.id,i.payload AS edition,i.resource_key,i.raw_revision
        FROM gazette_index_acts a JOIN gazette_indexing i ON i.id=a.index_id
        JOIN ingestion_resource_state r ON r.resource_key=i.resource_key AND r.raw_revision=i.raw_revision
        WHERE i.id=? AND a.unit_key=? AND a.state='confirmed' ''', (link['index_id'],grant['unit_key'])).fetchone()
    if row is None:
        return False
    act, edition = json.loads(row['act']), json.loads(row['edition'])
    if (act.get('index_generation') != edition['generation'] or edition['source_id'] != context['source_id']
            or edition['reader_revision'] != context['reader_revision'] or edition['definition'] != context['definition']
            or act.get('annex_relationship', {}).get('parent_unit_key') != context['record']['unit_locator']['unit_key']
            or identity(act.get('annex_relationship')) != link['relationship_sha256'] or _locator(row,act) != unit):
        return False
    try:
        annex_parent_current(db,dict(row),edition,{key:value for key,value in act.items() if key != 'index_generation'})
    except RouteChanged:
        return False
    return True
