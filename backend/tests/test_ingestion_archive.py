import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from collectors.archive import ArchiveEvidenceUnavailable, read_public_archive, validate_archive_key
from collectors.sources import archive_response
from app.ingestion_pdf import archived_pdf_path
from test_ingestion_gazette import edition_pdf


class PublicArchiveTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        env = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': str(self.root / 'public')})
        env.start()
        self.addCleanup(env.stop)
        self.body = edition_pdf([['Concurso publico de tecnologia com requisitos e remuneracao 12345.']])
        self.digest = hashlib.sha256(self.body).hexdigest()

    def test_reader_accepts_every_supported_writer_prefix(self):
        for prefix in ('Source-With-Hyphens', 'source_underscore', 'A' * 128):
            key = archive_response(prefix, self.body, self.digest)
            path, body = read_public_archive(key, self.digest, 25 * 1024 * 1024)
            self.assertEqual(body, self.body)
            self.assertEqual(str(path), archived_pdf_path({'archive_key': key, 'sha256': self.digest, 'media_type': 'application/pdf'}))

    def test_archive_alias_cannot_escape_the_public_partition(self):
        outside = self.root / 'private'
        outside.mkdir()
        (outside / self.digest).write_bytes(self.body)
        public = self.root / 'public'
        public.mkdir()
        (public / 'source').symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'boundary') as boundary:
            read_public_archive('source/' + self.digest, self.digest, 25 * 1024 * 1024)
        self.assertNotIsInstance(boundary.exception, ArchiveEvidenceUnavailable)

    def test_missing_bytes_have_typed_failure_without_exposing_private_path(self):
        with self.assertRaises(ArchiveEvidenceUnavailable) as unavailable:
            read_public_archive('missing/' + self.digest, self.digest, 25 * 1024 * 1024)
        self.assertEqual(str(unavailable.exception), 'Public archive bytes unavailable')
        self.assertIsInstance(unavailable.exception, ValueError)
        self.assertIsInstance(unavailable.exception.__cause__, FileNotFoundError)

    def test_invalid_keys_and_modified_or_oversized_bytes_are_rejected(self):
        for key in ('../' + self.digest, 'private/upload.pdf', '/source/' + self.digest,
                    '.objects/' + self.digest, 'source/' + 'b' * 64, 'A' * 129 + '/' + self.digest):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_archive_key(key, self.digest)
        key = archive_response('source', self.body, self.digest)
        with self.assertRaisesRegex(ValueError, 'boundary'):
            read_public_archive(key, self.digest, 10)
        path = self.root / 'public' / key
        path.write_bytes(b'modified content')
        with self.assertRaisesRegex(ValueError, 'integrity'):
            read_public_archive(key, self.digest, 25 * 1024 * 1024)
