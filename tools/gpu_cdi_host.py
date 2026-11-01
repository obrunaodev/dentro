"""Enable native CDI while preserving existing Docker settings and recovery packages."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import time


PACKAGES = {'nvidia-container-toolkit', 'nvidia-container-toolkit-base',
            'libnvidia-container-tools', 'libnvidia-container1'}
PIN = Path('/etc/apt/preferences.d/dentro-nvidia-container-toolkit')


def cdi_configuration(original):
    """Preserve host settings while enabling CDI and live restore."""
    if not isinstance(original, dict) or not isinstance(original.get('features', {}), dict):
        raise ValueError('Docker configuration and features must be objects')
    directories = original.get('cdi-spec-dirs', [])
    if not isinstance(directories, list) or any(not isinstance(path, str) or not path.startswith('/') for path in directories):
        raise ValueError('CDI directories must be absolute paths')
    return {**original, 'features': {**original.get('features', {}), 'cdi': True},
            'live-restore': True,
            'cdi-spec-dirs': list(dict.fromkeys([*directories, '/etc/cdi', '/var/run/cdi']))}


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def wait_live_restore(timeout=10):
    """Wait for Docker's asynchronous configuration reload before allowing a restart."""
    if not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError('Invalid live restore deadline')
    deadline = time.monotonic() + timeout
    while command('docker', 'info', '--format', '{{.LiveRestoreEnabled}}') != 'true':
        if time.monotonic() >= deadline:
            raise RuntimeError('Live restore did not activate; Docker was not restarted')
        time.sleep(.2)


def package_files(folder):
    files = sorted(folder.glob('*.deb'))
    names = [command('dpkg-deb', '-f', str(path), 'Package') for path in files]
    if len(names) != len(PACKAGES) or set(names) != PACKAGES:
        raise ValueError('Exactly four NVIDIA toolkit packages are required in ' + str(folder))
    return files


def container_states():
    ids = command('docker', 'ps', '-aq').split()
    records = json.loads(command('docker', 'inspect', *ids)) if ids else []
    return {item['Name']: {'running': item['State']['Running'], 'pid': item['State']['Pid'],
            'gpu': _requests_gpu(item),
            'project': (item['Config'].get('Labels') or {}).get('com.docker.compose.project')}
            for item in records}


def _requests_gpu(record):
    settings = record['HostConfig']
    if settings.get('DeviceRequests'):
        return True
    if any(device['PathOnHost'].startswith(('/dev/nvidia', 'nvidia.com/gpu='))
           for device in settings.get('Devices') or []):
        return True
    environment = dict(value.split('=', 1) for value in record['Config'].get('Env') or [])
    return settings['Runtime'] == 'nvidia' and environment.get('NVIDIA_VISIBLE_DEVICES', 'all') not in ('void', 'none', '')


def _maintenance_targets(before):
    gpu = [name for name, state in before.items() if state['running'] and state['gpu']]
    if any(before[name]['project'] != 'dentro' for name in gpu):
        raise ValueError('Another project is using a GPU; maintenance was not started')
    clients = ['/dentro-vision-worker-1', '/dentro-source-agent-1']
    return [name for name in clients if name in before and before[name]['running']] + gpu


def drain_dentro(before):
    names = _maintenance_targets(before)
    if names:
        subprocess.run(['docker', 'stop', '--time', '120', *names], check=True)
    return container_states()


def test_reload(image):
    """Verify native CDI survives a systemd reload in a disposable, network-isolated container."""
    container = command('docker', 'run', '--rm', '-d', '--network', 'none',
                        '--device', 'nvidia.com/gpu=all', '--entrypoint', 'python', image,
                        '-c', 'import time; time.sleep(180)')
    try:
        subprocess.run(['docker', 'exec', container, 'nvidia-smi', '-L'], check=True)
        subprocess.run(['systemctl', 'daemon-reload'], check=True)
        subprocess.run(['docker', 'exec', container, 'nvidia-smi', '-L'], check=True)
    finally:
        subprocess.run(['docker', 'stop', '--time', '1', container], check=True)


def preflight(root):
    new, old = package_files(root / 'packages-new'), package_files(root / 'packages-old')
    for path in new:
        if command('dpkg-deb', '-f', str(path), 'Version') != '1.20.1-1':
            raise ValueError('Unexpected candidate package version')
    for path in old:
        name = command('dpkg-deb', '-f', str(path), 'Package')
        if command('dpkg-query', '-W', '-f=${Version}', name) != command('dpkg-deb', '-f', str(path), 'Version'):
            raise ValueError('Recovery packages do not match installed versions')
    candidate = root / 'daemon.cdi-candidate.json'
    candidate.write_text(json.dumps(cdi_configuration(json.loads(Path('/etc/docker/daemon.json').read_text())), indent=2))
    subprocess.run(['dockerd', '--validate', '--config-file', str(candidate)], check=True)
    return new, candidate


def apply(root):
    new, candidate = preflight(root)
    before = container_states()
    _maintenance_targets(before)
    image = command('docker', 'inspect', 'dentro-inference-1', '--format', '{{.Config.Image}}')
    backup = Path('/var/backups/dentro-gpu-cdi') / time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    backup.mkdir(parents=True, mode=0o700)
    backup.chmod(0o700)
    for source in ('/etc/docker/daemon.json', '/etc/nvidia-container-runtime/config.toml'):
        shutil.copy2(source, backup / Path(source).name)
    (backup / 'containers.json').write_text(json.dumps(before))
    (backup / 'package-root.txt').write_text(str(root))
    if PIN.exists():
        shutil.copy2(PIN, backup / 'toolkit.pin')
    print('Recovery directory:', backup, flush=True)
    drained = drain_dentro(before)
    subprocess.run(['dpkg', '--force-confold', '-i', *map(str, new)], check=True)
    # Pop!_OS pins its packages at 1001; prevent a later update from reverting this tested toolkit.
    PIN.write_text('Package: ' + ' '.join(sorted(PACKAGES)) + '\nPin: version 1.20.1-1\nPin-Priority: 1002\n')
    subprocess.run(['nvidia-ctk', 'cdi', 'generate', '--output=/var/run/cdi/nvidia.yaml'], check=True)
    subprocess.run(['nvidia-ctk', 'cdi', 'list'], check=True)
    _activate(candidate, image, drained)


def _activate(candidate, image, drained):
    shutil.copyfile(candidate, '/etc/docker/daemon.json')
    subprocess.run(['systemctl', 'reload', 'docker'], check=True)
    wait_live_restore()
    subprocess.run(['systemctl', 'restart', 'docker'], check=True)
    test_reload(image)
    after = container_states()
    for name, state in drained.items():
        if after.get(name) != state:
            raise RuntimeError('Container state or PID changed: ' + name)
    print('CDI enabled; other services preserved. Dentro GPU services await CDI validation.', flush=True)


def resume(backup):
    """Finish activation after a failed reload check without reinstalling or replacing the original backup."""
    if not (backup / 'containers.json').is_file():
        raise ValueError('Original maintenance backup is required')
    before = container_states()
    if any(item['running'] and item['gpu'] for item in before.values()):
        raise ValueError('GPU containers must remain drained before resuming')
    for name in PACKAGES:
        if command('dpkg-query', '-W', '-f=${Version}', name) != '1.20.1-1':
            raise ValueError('Candidate toolkit packages are not fully installed')
    candidate = backup / 'daemon.resume.json'
    candidate.write_text(json.dumps(cdi_configuration(json.loads(Path('/etc/docker/daemon.json').read_text())), indent=2))
    subprocess.run(['dockerd', '--validate', '--config-file', str(candidate)], check=True)
    image = command('docker', 'inspect', 'dentro-inference-1', '--format', '{{.Config.Image}}')
    _activate(candidate, image, before)


def rollback(backup):
    if any(item['running'] and item['gpu'] for item in container_states().values()):
        raise ValueError('Drain all GPU containers before rollback')
    root = Path((backup / 'package-root.txt').read_text())
    original = json.loads((backup / 'daemon.json').read_text())
    # Keep existing CPU containers alive through the recovery restart as well.
    Path('/etc/docker/daemon.json').write_text(json.dumps({**original, 'live-restore': True}))
    subprocess.run(['systemctl', 'reload', 'docker'], check=True)
    wait_live_restore()
    subprocess.run(['dpkg', '--force-confold', '-i', *map(str, package_files(root / 'packages-old'))], check=True)
    shutil.copy2(backup / 'config.toml', '/etc/nvidia-container-runtime/config.toml')
    subprocess.run(['systemctl', 'restart', 'docker'], check=True)
    shutil.copy2(backup / 'daemon.json', '/etc/docker/daemon.json')
    subprocess.run(['systemctl', 'reload', 'docker'], check=True)
    if (backup / 'toolkit.pin').exists():
        shutil.copy2(backup / 'toolkit.pin', PIN)
    else:
        PIN.unlink(missing_ok=True)
    print('Original packages and configuration restored; GPU containers remain drained')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('check', 'apply', 'resume', 'rollback'))
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    if args.mode != 'check' and os.geteuid() != 0:
        parser.error('Run apply/rollback with sudo in your own terminal')
    if args.mode == 'check':
        preflight(args.directory)
    elif args.mode == 'apply':
        apply(args.directory)
    elif args.mode == 'resume':
        resume(args.directory)
    else:
        rollback(args.directory)
