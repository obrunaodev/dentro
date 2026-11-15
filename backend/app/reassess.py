"""Repair historical classifications using archived text without fetching official sources."""
import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .postgres import open_repository
from .snapshot import export_snapshot
from .assessment import ASSESSMENT_VERSION
from collectors.association import document_association
from .notice_reconciliation import reconcile_exact_notices, undo_exact_notice_alias
from .observation_inputs import observation_input


TARGET_VERSION = ASSESSMENT_VERSION


def _reassociate_documents(observation):
    for document in observation.get('documents', []):
        association = document_association(document, observation)
        if association is None:
            continue
        document['notice_association'] = association
        if association['status'] != 'matched_notice':
            document['relationship'] = 'unassociated'
            origin = document.pop('diary_origin', None)
            if origin is not None:
                document['discovery_origin'] = origin
    return observation


def _candidate_batch(repo, after_id, limit, catalog_only=False):
    with repo.connection() as db:
        version = repo._json_field(db, 'source_observations.payload', 'assessment', 'version')
        mode = repo._json_field(db, 'source_runs.result', 'collection_mode')
        marker = repo._json_field(db, 'repaired.result', 'reclassified_observation_id')
        repaired_version = repo._json_field(db, 'repaired.result', 'target_version')
        catalog_filter = ''
        if catalog_only:
            reference = repo._json_field(db, 'opportunities.payload', 'observation_id')
            parent_mode = repo._json_field(db, 'catalog_run.result', 'collection_mode')
            original = repo._json_field(db, 'catalog_run.result', 'reclassified_observation_id')
            # Automatic records point at derived evidence after a repair; upgrade its original on later rule versions.
            catalog_filter = f'''AND source_observations.rowid IN (
                SELECT CASE WHEN {parent_mode}='reclassification' THEN CAST({original} AS BIGINT)
                    ELSE CAST({reference} AS BIGINT) END FROM opportunities
                LEFT JOIN source_observations AS catalog_observation ON catalog_observation.rowid=CAST({reference} AS BIGINT)
                LEFT JOIN source_runs AS catalog_run ON catalog_run.id=catalog_observation.run_id
                WHERE opportunities.category<>'alias')'''
        if hasattr(db, 'raw'):
            full_text = """EXISTS (SELECT 1 FROM jsonb_array_elements(CASE
                WHEN jsonb_typeof(source_observations.payload::jsonb->'documents')='array'
                THEN source_observations.payload::jsonb->'documents' ELSE '[]'::jsonb END)
                    WITH ORDINALITY AS documents(document,document_number)
                CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(document->'pages')='array'
                    THEN document->'pages' ELSE '[]'::jsonb END) WITH ORDINALITY AS pages(page,page_number)
                WHERE document->>'status'='extracted' AND (
                    jsonb_typeof(page->'text')='string' AND trim(page->>'text')<>'' OR
                    source_observations.payload_storage_version=2 AND EXISTS(
                        SELECT 1 FROM observation_snapshot_strings slot
                        WHERE slot.snapshot_id=source_observations.payload_snapshot_id
                          AND slot.json_pointer='/documents/'||(document_number-1)::text||'/pages/'||
                              (page_number-1)::text||'/text')))"""
        else:
            full_text = """EXISTS (SELECT 1 FROM json_each(source_observations.payload,'$.documents') AS document
                JOIN json_each(CASE WHEN document.type<>'object' THEN '[]'
                    WHEN json_type(document.value,'$.pages')='array'
                    THEN json_extract(document.value,'$.pages') ELSE '[]' END) AS page
                WHERE CASE WHEN document.type='object' THEN json_extract(document.value,'$.status') END='extracted'
                    AND trim(CASE WHEN page.type='object' THEN CASE WHEN json_type(page.value,'$.text')='text'
                        THEN json_extract(page.value,'$.text') END END)<>'')"""
        rows = db.execute(f'''SELECT source_observations.rowid AS id,source_observations.run_id,
                source_runs.source_id,source_runs.checked_at,source_runs.status
            FROM source_observations JOIN source_runs ON source_runs.id=source_observations.run_id
            WHERE source_observations.rowid>? AND source_runs.source_id<>'history'
                AND COALESCE({mode},'daily')<>'reclassification' AND COALESCE(CAST({version} AS INTEGER),0)<?
                {catalog_filter} AND {full_text} AND NOT EXISTS (SELECT 1 FROM source_runs AS repaired
                    WHERE CAST({marker} AS BIGINT)=source_observations.rowid
                    AND COALESCE(CAST({repaired_version} AS INTEGER),3)>=?)
            ORDER BY source_observations.rowid LIMIT ?''', (after_id, TARGET_VERSION, TARGET_VERSION, limit)).fetchall()
        # Slot presence schedules a verified read; it never means the text is accepted.
        return [observation_input(db, row['id'], row['source_id']) for row in rows]


def run_reassessment(repo, limit=None, batch_size=25, catalog_only=False):
    """Reclassify each original archived observation once, retaining its original evidence clock."""
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError('Reclassification limit must be positive')
    if type(batch_size) is not int or not 1 <= batch_size <= 100:
        raise ValueError('Reclassification batch size must be between 1 and 100')
    if type(catalog_only) is not bool:
        raise ValueError('Catalog-only reclassification flag must be boolean')
    counts, processed, after_id = {}, 0, 0
    while limit is None or processed < limit:
        size = batch_size if limit is None else min(batch_size, limit - processed)
        batch = _candidate_batch(repo, after_id, size, catalog_only=catalog_only)
        if not batch:
            break
        for row in batch:
            result = {'source': row['source_id'], 'status': 'partial', 'checked_at': row['checked_at'],
                      'collection_mode': 'reclassification', 'reclassified_observation_id': row['id'],
                      'target_version': TARGET_VERSION,
                      'original_run_id': row['run_id'], 'original_status': row['status'],
                      'reprocessed_at': datetime.now(timezone.utc).isoformat(),
                      'limitation': 'Reclassificação local de documentos arquivados; nenhuma consulta à fonte.',
                      'observations': [_reassociate_documents(json.loads(row['payload']))]}
            repo.record_source_run(row['source_id'], result, observation_token=row['storage_token'])
            processed += 1
            counts[row['source_id']] = counts.get(row['source_id'], 0) + 1
            after_id = row['id']
    return {'target_version': TARGET_VERSION, 'reclassified_observations': processed, 'source_counts': counts}


def main():
    """Reassess the persisted corpus and atomically refresh its public snapshot."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, help='Maximum original observations to repair in this invocation')
    parser.add_argument('--batch-size', type=int, default=25)
    parser.add_argument('--catalog-only', action='store_true', help='Repair only evidence referenced by current catalog records')
    parser.add_argument('--reconcile-exact-notices', action='store_true', help='Consolidate proven duplicates after repairing classifications')
    parser.add_argument('--undo-alias', metavar='ID', help='Restore one previously consolidated catalog record')
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1 or not 1 <= args.batch_size <= 100:
        parser.error('Use a positive limit and a batch size between 1 and 100')
    if args.undo_alias and (args.reconcile_exact_notices or args.limit is not None or args.catalog_only):
        parser.error('Undo an alias separately from classification repair')
    data_dir = Path(os.environ.get('DENTRO_DATA_DIR', './data'))
    repo = open_repository(data_dir, os.environ.get('DATABASE_URL'))
    if args.undo_alias:
        result = undo_exact_notice_alias(repo, args.undo_alias)
    else:
        result = run_reassessment(repo, args.limit, args.batch_size, catalog_only=args.catalog_only)
        if args.reconcile_exact_notices:
            result['reconciliation'] = reconcile_exact_notices(repo)
    snapshot = os.environ.get('DENTRO_PUBLIC_SNAPSHOT', str(data_dir / 'public' / 'catalog.json'))
    export_snapshot(repo, snapshot)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
