"""Work bounded CPU or separately admitted Qwen tasks over acquired official attachments."""

import argparse
from contextlib import ExitStack
import json
import math
import time

from rebuild.evidence.spool import MAX_REVIEWED_PDF_BYTES
from rebuild.evidence.storage import MAX_PUBLIC_HTML_BYTES, StorageError
from rebuild.institutions.source import digest
from rebuild.listings import dossier_extraction_store as store
from rebuild.listings.dossier_extraction_page import Evidence, extract_html, extract_pdf_page, image_inventory
from rebuild.native.adapter import NativeExtractionError, SECONDS, open_document
from rebuild.native.ocr import DPI, page_dimensions
from rebuild.native.pixel_vision import MAX_CROP_PIXELS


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
        if not 0 < size <= limit:
            raise ValueError('dossier_object_outside_format_bound')
        raw = self.storage.read(checksum)
        if raw is None or len(raw) != size or digest(raw) != checksum:
            raise ValueError('dossier_object_missing_or_mismatched')
        if form == 'pdf':
            deadline = time.monotonic() + SECONDS
            self.document = self.cached.enter_context(open_document(raw, deadline=deadline, max_pdf_bytes=limit))
        else:
            self.html = raw
        self.checksum = checksum

    def prepare(self, connection, task):
        """Schedule the exact physical pages or the one logical HTML unit."""
        checksum, form, size, _ = task
        try:
            self.open(checksum, form, size)
        except (OSError, StorageError, ValueError) as error:
            return store.save_document(connection, task, issue=str(error)[:240])
        return store.save_document(connection, task, units=1 if form == 'html' else self.document.page_count)

    def page(self, connection, task, provider):
        """Run exactly one CPU or Qwen page attempt and checkpoint its outcome."""
        checksum, unit, form, size, count, _ = task
        try:
            self.open(checksum, form, size)
            if provider is not None:
                return store.save_vision(connection, task, _vision_candidate(self.document, unit, provider))
            if form == 'html':
                result = extract_html(self.html)
            else:
                if self.document.page_count != count:
                    raise ValueError('dossier_page_count_mismatch')
                result = extract_pdf_page(self.document, unit, self._page_images(unit))
        except (OSError, StorageError, ValueError) as error:
            if provider is not None:
                return store.save_vision(connection, task, {'state': 'unavailable', 'issue': str(error)[:240]})
            result = Evidence('cpu_failed', 'cpu-extraction', '1', issue=str(error)[:240])
        return store.save_cpu(connection, task, result)

    def _page_images(self, unit):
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

    def run(self, connection, *, limit=50, seconds=60, provider=None):
        """Advance at most the requested number of leased attempts under finite tool budgets."""
        if type(limit) is not int or not 1 <= limit <= 100 or type(seconds) is not int or not 1 <= seconds <= 150:
            raise ValueError('Bounded batch length and deadline required')
        vision = provider is not None
        deadline = time.monotonic() + seconds
        counts = {}
        with store.slot(connection, vision=vision) as acquired:
            if not acquired:
                return {'held': 1}
            store.expire(connection, vision=vision)
            if not vision:
                store.seed(connection)
            for _ in range(limit):
                if time.monotonic() >= deadline:
                    break
                task = store.claim_unit(connection, vision=vision, preferred=self.checksum)
                if task:
                    state = self.page(connection, task, provider)
                elif not vision and (task := store.claim_document(connection)):
                    state = self.prepare(connection, task)
                else:
                    break
                counts[state] = counts.get(state, 0) + 1
        return counts


def _vision_candidate(document, unit, provider):
    # The pinned provider independently enforces page/crop, model, PNG and generation bounds.
    # Its output is a review candidate. It cannot upgrade a retrieval or fact decision.
    width, height = page_dimensions(document, unit, deadline=time.monotonic() + SECONDS)
    scale = 72 / DPI
    row_pixels = math.ceil(width / scale)
    strip_pixels = MAX_CROP_PIXELS // row_pixels - 2
    if strip_pixels < 1 or height > 4 * strip_pixels * scale:
        raise NativeExtractionError('Vision page exceeds the four-strip pixel budget')
    raw = document.path.read_bytes()
    strips = []
    for index in range(math.ceil(height / (strip_pixels * scale))):
        top, bottom = index * strip_pixels * scale, min(height, (index + 1) * strip_pixels * scale)
        crop = (0.0, top, width, bottom)
        observation = provider.transcribe(raw, unit, crop, crop)
        if observation['document_sha256'] != document.document_sha256 or observation['page'] != unit:
            raise NativeExtractionError('Vision returned a different source unit')
        strips.append({key: observation[key] for key in (
            'profile_digest', 'request_id', 'target', 'state', 'transcript', 'issues')})
    return {'method': 'qwen-pixel', 'strips': strips, 'literal_verified': False}


def main():
    """Run one bounded CPU batch. Vision requests stay queued for shared admission."""
    from rebuild.listings.runner import configured_public_storage, connect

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
