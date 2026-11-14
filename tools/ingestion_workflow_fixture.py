"""Serve the real API over an isolated synthetic ingestion workflow for browser acceptance."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import threading
from unittest.mock import patch


def prepare_fixture():
    """Build stored evidence through actual workers; substitute only publisher and model I/O."""
    from test_ingestion_integrated_release import IntegratedReleaseSqliteTest
    from collectors.archive import read_public_archive
    from collectors.sources import LIMIT, PDF_LIMIT
    fixture = IntegratedReleaseSqliteTest('test_account_selection_to_stored_pdf_catalog_and_private_chat')
    fixture.setUp()
    fixture.test_account_selection_to_stored_pdf_catalog_and_private_chat()
    admin = fixture.repo.create_user('admin', '123456', role='admin')
    fixture.repo.set_profile(admin, 'Perfil sintético de validação: interesse em cargos de TI.')
    source = fixture.select(admin)
    with fixture.repo.connection() as db:
        record = json.loads(db.execute('SELECT payload FROM discovery_records WHERE source_id=? LIMIT 1', (source['id'],)).fetchone()[0])
        versions = db.execute('''SELECT resource.url,version.payload FROM ingestion_resource_state state
            JOIN linked_resources resource ON resource.resource_key=state.resource_key
            JOIN resource_versions version ON version.resource_key=state.resource_key AND version.revision=state.raw_revision''').fetchall()
    receipt = record['listing_evidence']
    _, listing = read_public_archive(receipt['archive_key'], receipt['sha256'], LIMIT)
    documents = {}
    for row in versions:
        document = json.loads(row['payload'])
        if document['media_type'] == 'application/pdf':
            _, documents[row['url']] = read_public_archive(document['archive_key'], document['sha256'], PDF_LIMIT)
    fixture.main.BOOTSTRAP_PASSWORD = '123456'
    os.environ['DENTRO_AUTO_ADMIN'] = '1'
    os.environ['DENTRO_AGENT_ENABLED'] = '1'
    return fixture, source, listing, documents


def fixture_answer(question, documents, **options):
    """Return an explicitly labeled model-boundary fixture with a real stored-page citation."""
    if not isinstance(question, str) or not isinstance(documents, list):
        raise ValueError('Invalid browser chat fixture input')
    document = next(item for item in documents if item['id'].startswith('workspace-') and item['pages'])
    page = document['pages'][0]
    return {'answer': 'TESTE ISOLADO — trecho recuperado do conteúdo armazenado: ' + page['text'][:500],
            'citations': [{'document_id': document['id'], 'page': page['page']}]}


def refresh_fixture(fixture, source, listing, documents, state, stopping):
    """Drain user-requested refreshes through the existing queue using captured transport bytes."""
    from app.ingestion_dispatch import dispatch_source
    from app.ingestion_projection import dispatch_workspace_projections
    from app.catalog_projection import dispatch_catalog
    from app.worker import process_job
    import time
    while not stopping.wait(0.25):
        job = fixture.queue.claim(['research'])
        if job is None:
            continue
        try:
            process_job(fixture.repo, fixture.queue, job, fixture.snapshot)
            dispatch_source(fixture.repo, source['id'], source, datetime.now(timezone.utc).isoformat())
            with patch('collectors.sources.fetch', return_value=listing):
                for _ in range(16):
                    task = fixture.queue.claim(['ingestion_listing'])
                    if task is None:
                        break
                    process_job(fixture.repo, fixture.queue, task, fixture.snapshot)
            for _ in range(32):
                task = fixture.queue.claim(['ingestion_admission'])
                if task is None:
                    break
                process_job(fixture.repo, fixture.queue, task, fixture.snapshot)
            fixture.process_pdfs(documents)
            dispatch_workspace_projections(fixture.repo, {source['id']})
            for kind in ('ingestion_project', 'catalog_publish'):
                if kind == 'catalog_publish':
                    dispatch_catalog(fixture.repo, fixture.snapshot, int(time.time()) + 60)
                while (task := fixture.queue.claim([kind])) is not None:
                    outcome = process_job(fixture.repo, fixture.queue, task, fixture.snapshot)
                    if outcome in ('retry', 'dead', 'superseded'):
                        raise RuntimeError('Fixture refresh failed: ' + outcome)
            state['completed_refreshes'] += 1
        except Exception as error:
            # A visible fixture failure must never masquerade as completed crawler work.
            state['error'] = type(error).__name__ + ': ' + str(error)[:300]


def main():
    """Run only synthetic disposable data, bound to a separately published loopback test port."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--host', choices=('127.0.0.1', '0.0.0.0'), default='127.0.0.1')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not os.environ.get('DENTRO_TEST_DATABASE_URL'):
        raise ValueError('Browser fixture requires an isolated DENTRO_TEST_DATABASE_URL and a valid port')
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / 'backend'), str(root / 'backend/tests')]
    os.environ.update(DENTRO_AGENT_ENABLED='0', DENTRO_SECURE_COOKIE='0',
                      DENTRO_ALLOWED_ORIGINS='http://127.0.0.1:5181,http://localhost:5181')
    fixture, source, listing, documents = prepare_fixture()
    stopping = threading.Event()
    state = {'synthetic': True, 'model_io': 'controlled fixture', 'completed_refreshes': 0, 'error': None}
    fixture.main.app.get('/__fixture/status')(lambda: dict(state))
    thread = threading.Thread(target=refresh_fixture, args=(fixture, source, listing, documents, state, stopping), daemon=True)
    thread.start()
    import uvicorn
    try:
        with patch.object(fixture.main, 'answer_question', side_effect=fixture_answer):
            uvicorn.run(fixture.main.app, host=args.host, port=args.port)
    finally:
        stopping.set()
        thread.join(timeout=5)
        fixture.doCleanups()


if __name__ == '__main__':
    main()
