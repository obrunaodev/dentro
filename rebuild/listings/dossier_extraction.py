"""Work bounded CPU or separately admitted Qwen tasks over acquired official attachments."""

import argparse
from contextlib import ExitStack
import json
import time

from rebuild.transport.spool import MAX_REVIEWED_PDF_BYTES
from rebuild.evidence.storage import MAX_PUBLIC_HTML_BYTES, StorageError
from rebuild.core.encoding import digest
from rebuild.listings import dossier_extraction_store as store, dossier_publisher_original as publisher
from rebuild.listings.dossier_extraction_page import Evidence, extract_html, extract_pdf_page, image_inventory
from rebuild.native.adapter import NativeExtractionError, SECONDS, open_document


class Worker:
    """Keep only one verified attachment staged per worker, reused across page commits."""

    def __init__(self, storage):
        self.storage = storage
        self.cached = ExitStack()
        self.checksum = self.document = self.images = self.html = None

    def close(self):
        """Remove the staged source and release the worker cache."""
        self.cached.close()
        self.checksum = self.document = self.images = self.html = None

    def open(self, checksum, form, size):
        """Open only hash-matched D03 bytes under its original format and size limits."""
        if self.checksum == checksum:
            return
        self.close()
        limit = MAX_REVIEWED_PDF_BYTES if form == 'pdf' else MAX_PUBLIC_HTML_BYTES
        if form == 'gazette_json':
            limit = publisher.chapter.ORIGINAL_LIMIT
        if not 0 < size <= limit:
            raise ValueError('dossier_object_outside_format_bound')
        raw = self.storage.read(checksum)
        if raw is None or len(raw) != size or digest(raw) != checksum:
            raise ValueError('dossier_object_missing_or_mismatched')
        if form == 'pdf':
            deadline = time.monotonic() + SECONDS
            self.document = self.cached.enter_context(open_document(raw, deadline=deadline, max_pdf_bytes=limit))
        elif form == 'gazette_json':
            self.html = publisher.sections(raw)
        else:
            self.html = raw
        self.checksum = checksum

    def prepare(self, connection, task):
        """Schedule the exact physical pages or the one logical HTML unit."""
        checksum, form, size, _ = task
        try:
            self.open(checksum, form, size)
        except (OSError, StorageError, ValueError, RecursionError) as error:
            return store.save_document(connection, task, issue=str(error)[:240])
        units = self.document.page_count if form == 'pdf' else len(self.html) if form == 'gazette_json' else 1
        return store.save_document(connection, task, units=units)

    def page(self, connection, task):
        """Run exactly one CPU page attempt and checkpoint its outcome."""
        checksum, unit, form, size, count, _ = task
        try:
            self.open(checksum, form, size)
            if form == 'gazette_json':
                if count != len(self.html) or not 1 <= unit <= count:
                    raise ValueError('publisher_article_section_count_changed')
                result = self.html[unit - 1]
            elif form == 'html':
                result = extract_html(self.html)
            else:
                if self.document.page_count != count:
                    raise ValueError('dossier_page_count_mismatch')
                result = extract_pdf_page(self.document, unit, self.page_images(unit))
        except (OSError, StorageError, ValueError, RecursionError) as error:
            result = Evidence('cpu_failed', 'cpu-extraction', '1', issue=str(error)[:240])
        return store.save_cpu(connection, task, result)

    def page_images(self, unit):
        """Reuse the attachment image inventory, isolating warnings to affected pages."""
        if self.images is None:
            try:
                self.images = image_inventory(self.document)
            except NativeExtractionError:
                self.images = False
        if self.images is not False:
            return self.images.get(unit, ())
        # A warning on one physical page does not hide coverage on other pages.
        try:
            return image_inventory(self.document, unit).get(unit, ())
        except NativeExtractionError:
            return None

    def run(self, connection, *, limit=50, seconds=60):
        """Advance a bounded batch of CPU work under finite tool budgets."""
        if type(limit) is not int or not 1 <= limit <= 100 or type(seconds) is not int or not 1 <= seconds <= 150:
            raise ValueError('Bounded batch length and deadline required')
        deadline = time.monotonic() + seconds
        counts = {}
        with store.slot(connection, vision=False) as acquired:
            if not acquired:
                return {'held': 1}
            store.expire(connection, vision=False)
            store.seed(connection)
            for _ in range(limit):
                if time.monotonic() >= deadline:
                    break
                task = store.claim_unit(connection, vision=False, preferred=self.checksum)
                if task:
                    state = self.page(connection, task)
                elif task := store.claim_document(connection):
                    state = self.prepare(connection, task)
                else:
                    break
                counts[state] = counts.get(state, 0) + 1
        return counts

    def run_vision(self, connection, upstream_context, pins, *, lock_root, scope, limit=6, seconds=150,
                   lock_seconds=.1):
        """Run scoped Qwen review under the shared reservation through runtime teardown."""
        from rebuild.listings.dossier_extraction_vision import run_vision
        return run_vision(self, connection, upstream_context, pins, lock_root=lock_root, scope=scope,
                          limit=limit, seconds=seconds, lock_seconds=lock_seconds)


def main():
    """Run one bounded CPU batch."""
    from rebuild.listings.runner import configured_public_storage
    from rebuild.institutions.sync import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, default=50)
    parser.add_argument('--seconds', type=int, default=60)
    args = parser.parse_args()
    worker = Worker(configured_public_storage())
    try:
        with connect() as connection:
            print(json.dumps(worker.run(connection, limit=args.limit, seconds=args.seconds)))
    finally:
        worker.close()


if __name__ == '__main__':
    main()
