import unittest

from rebuild.catalog.images import IMAGES, ROOT, contents, rendered


class ImageContents(unittest.TestCase):
    def test_checked_in_files_match_the_entrypoints(self):
        for path, text in rendered().items():
            with self.subTest(path=path):
                self.assertEqual((ROOT / path).read_text(), text,
                                 'regenerate with `python -m rebuild.catalog.images`')

    def test_images_ship_no_tests_or_browser_scripts(self):
        for path, spec in IMAGES.items():
            names = [file.rsplit('/', 1)[-1] for file in contents(spec['entrypoints'])]
            with self.subTest(path=path):
                self.assertEqual([n for n in names if n.startswith(('test_', 'verify_'))], [])

    def test_the_vps_image_holds_no_iaia_service(self):
        vps = contents(IMAGES['rebuild/catalog/Dockerfile']['entrypoints'])
        # publisher.py is still copied: accounts/scope_feed imports its NoRedirect handler.
        for module in ('private_iaia_api.py', 'official_archive_services.py', 'private_worker.py'):
            self.assertFalse(any(path.endswith('/' + module) for path in vps), module)

    def test_data_files_read_beside_modules_are_copied(self):
        vps = contents(IMAGES['rebuild/catalog/Dockerfile']['entrypoints'])
        self.assertIn('rebuild/catalog/pilot.json', vps)
        self.assertIn('rebuild/accounts/careers.json', vps)
        iaia = contents(IMAGES['rebuild/catalog/iaia.Dockerfile']['entrypoints'])
        self.assertIn('rebuild/catalog/synthetic.json', iaia)


if __name__ == '__main__':
    unittest.main()
