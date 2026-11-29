from contextlib import redirect_stdout
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rebuild.infra.match_releases import main, sources


CAPTURE = """## host
iaia
## containers: mounts and environment variable names
/dentro-x\timage=sha\tmounts=/tree->/opt/dentro:ro\tenv=PATH
## code under /opt/dentro, per mounted source
### source=/overlay/a.py destination=/opt/dentro/rebuild/a.py
bbbb\trebuild/a.py
### source=/tree destination=/opt/dentro
aaaa\trebuild/a.py
cccc\trebuild/b.py
dddd\trebuild/hotfix.py
"""


class MatchReleases(unittest.TestCase):
    def test_sources_group_files_by_mount(self):
        with TemporaryDirectory() as folder:
            capture = Path(folder, 'capture.txt')
            capture.write_text(CAPTURE)
            found = sources(capture)
        self.assertEqual(found[('/tree', '/opt/dentro')],
                         {'rebuild/a.py': 'aaaa', 'rebuild/b.py': 'cccc', 'rebuild/hotfix.py': 'dddd'})
        self.assertEqual(found[('/overlay/a.py', '/opt/dentro/rebuild/a.py')], {'rebuild/a.py': 'bbbb'})

    def test_report_separates_target_older_and_uncommitted_files(self):
        with TemporaryDirectory() as folder:
            paths = {name: Path(folder, name) for name in ('capture', 'blobs', 'target')}
            paths['capture'].write_text(CAPTURE)
            paths['blobs'].write_text('aaaa\nbbbb\ncccc\n')
            paths['target'].write_text('aaaa\trebuild/a.py\neeee\trebuild/b.py\n')
            out = io.StringIO()
            with redirect_stdout(out):
                main(paths['capture'], paths['blobs'], paths['target'])
        report = out.getvalue()
        self.assertIn('/tree -> /opt/dentro: 3 files, 1 as target, 1 other committed versions, 1 in no commit', report)
        self.assertIn('    in no commit: rebuild/hotfix.py', report)
        self.assertIn('/overlay/a.py -> /opt/dentro/rebuild/a.py: 1 files, 0 as target, 1 other committed versions, '
                      '0 in no commit', report)


if __name__ == '__main__':
    unittest.main()
