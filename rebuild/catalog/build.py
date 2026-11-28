"""Build the isolated B2.1 candidate using already approved offline dependencies."""
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
# The reviewed dentro-runtime:local image; rebuild/requirements-runtime.txt lists its packages.
BASE = 'sha256:510eb6033655057ba8de8b498d2ea7d7b33bdc8faa82c353aae954c469a98e26'


def build():
    """Check the runtime image and frontend dependencies, then build this candidate."""
    image = subprocess.check_output(['docker', 'image', 'inspect', 'dentro-runtime:local', '--format', '{{.Id}}'], text=True).strip()
    if image != BASE:
        raise SystemExit('Unreviewed local runtime')
    import json
    web = ROOT / 'rebuild/catalog/web'
    lock = json.loads((ROOT / 'frontend/package-lock.json').read_text())
    manifest = json.loads((web / 'package.json').read_text())
    for group in ('dependencies', 'devDependencies'):
        for name, version in manifest[group].items():
            installed = json.loads((ROOT / 'frontend/node_modules' / name / 'package.json').read_text())
            if installed['version'] != version or lock['packages']['node_modules/' + name]['version'] != version:
                raise SystemExit('Dependency mismatch: ' + name)
    modules = web / 'node_modules'
    if not modules.exists():
        modules.symlink_to('../../../frontend/node_modules')
    if modules.resolve() != (ROOT / 'frontend/node_modules').resolve():
        raise SystemExit('Unexpected dependency directory')
    node = os.environ.get('NODE_BINARY', 'node')
    if not subprocess.check_output([node, '--version'], text=True).startswith('v24.'):
        raise SystemExit('Node 24 required')
    for script, args in [('typescript/bin/tsc', ['--noEmit']), ('vite/bin/vite.js', ['build'])]:
        subprocess.run([node, str(modules / script), *args], cwd=web, check=True)
    subprocess.run(['docker', 'compose', '--profile', 'commands', '-f', str(ROOT / 'rebuild/catalog/compose.yaml'),
                    'build', '--pull=false'], cwd=ROOT, check=True)


if __name__ == '__main__':
    build()
