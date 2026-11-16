"""Build the shell from verified local artifacts without package installation."""
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / 'rebuild/app/web'
BASE = 'sha256:510eb6033655057ba8de8b498d2ea7d7b33bdc8faa82c353aae954c469a98e26'


def build():
    image = subprocess.check_output(['docker', 'image', 'inspect', 'dentro-runtime:local',
                                     '--format', '{{.Id}}'], text=True).strip()
    if image != BASE:
        raise SystemExit('Local API base does not match the reviewed image')
    node = os.environ.get('NODE_BINARY', 'node')
    version = subprocess.check_output([node, '--version'], text=True).strip()
    if not version.startswith('v24.'):
        raise SystemExit('Use Node 24 via NODE_BINARY')
    manifest = json.loads((WEB / 'package.json').read_text())
    lock = json.loads((ROOT / 'frontend/package-lock.json').read_text())
    for group in ('dependencies', 'devDependencies'):
        for name, expected in manifest[group].items():
            installed = json.loads((ROOT / 'frontend/node_modules' / name / 'package.json').read_text())
            if installed['version'] != expected or lock['packages']['node_modules/' + name]['version'] != expected:
                raise SystemExit('Installed dependency differs from the approved lockfile: ' + name)
    modules = WEB / 'node_modules'
    if not modules.exists():
        modules.symlink_to('../../../frontend/node_modules')
    if modules.resolve() != (ROOT / 'frontend/node_modules').resolve():
        raise SystemExit('Unexpected frontend dependency directory')
    for script, arguments in [('typescript/bin/tsc', ['--noEmit']), ('vite/bin/vite.js', ['build'])]:
        subprocess.run([node, str(modules / script), *arguments], cwd=WEB, check=True)
    subprocess.run(['docker', 'compose', '-f', str(ROOT / 'rebuild/app/compose.yaml'),
                    'build', '--pull=false'], check=True, cwd=ROOT)


if __name__ == '__main__':
    build()
