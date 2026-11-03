"""Capture private boot and service recovery data without changing host configuration."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import subprocess
import tarfile
from datetime import datetime, timezone


CONFIG_PATHS = (
    '/boot', '/etc/default/grub', '/etc/grub.d', '/etc/initramfs-tools',
    '/etc/modprobe.d', '/etc/modules-load.d', '/etc/systemd/system',
    '/etc/docker', '/etc/nvidia-container-runtime', '/etc/cdi', '/var/run/cdi',
)
READ_COMMANDS = {
    'kernel': ['uname', '-a'],
    'packages': ['dpkg-query', '-W', '-f', '${binary:Package} ${Version}\n'],
    'services': ['systemctl', 'list-units', '--all', '--no-pager', '--plain'],
    'enabled-services': ['systemctl', 'list-unit-files', '--no-pager'],
    'gpu-state': ['nvidia-smi', '-q', '-x'],
    'gpu-processes': ['nvidia-smi', '--query-compute-apps=pid,gpu_uuid,process_name,used_memory', '--format=csv'],
    'grub-environment': ['grub-editenv', '/boot/grub/grubenv', 'list'],
}


def _checksum(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def archive_configs(paths, destination):
    """Archive explicit absolute paths without dereferencing configuration symlinks."""
    if not isinstance(paths, (tuple, list)) or any(not isinstance(path, Path) or not path.is_absolute() for path in paths):
        raise ValueError('Configuration sources must be absolute paths')
    if not isinstance(destination, Path) or destination.exists():
        raise ValueError('Backup archive must be a new path')
    with tarfile.open(destination, 'x:gz', dereference=False) as archive:
        for path in paths:
            if path.exists() or path.is_symlink():
                archive.add(path, arcname=str(path).lstrip('/'))
    destination.chmod(0o600)


def verify_manifest(directory):
    """Reject altered or incomplete snapshot files before any recovery uses them."""
    if not isinstance(directory, Path):
        raise ValueError('Invalid snapshot directory')
    manifest = json.loads((directory / 'manifest.json').read_text())
    if not isinstance(manifest.get('sha256'), dict) or not manifest['sha256']:
        raise ValueError('Missing snapshot checksums')
    for name, expected in manifest['sha256'].items():
        if Path(name).name != name or not isinstance(expected, str) or len(expected) != 64:
            raise ValueError('Invalid snapshot member')
        if _checksum(directory / name) != expected:
            raise ValueError('Snapshot checksum mismatch: ' + name)
    return manifest


def capture(directory):
    """Save boot files, container configuration and observed runtime settings as root."""
    if not isinstance(directory, Path) or not directory.is_absolute():
        raise ValueError('Snapshot directory must be absolute')
    if os.geteuid() != 0:
        raise PermissionError('Root is required to read the existing kernel and private configuration')
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    archive_configs([Path(path) for path in CONFIG_PATHS], directory / 'host-config.tar.gz')
    for name, command in READ_COMMANDS.items():
        result = subprocess.run(command, capture_output=True, text=True, timeout=90, check=False)
        (directory / (name + '.json')).write_text(json.dumps({'command': command, 'returncode': result.returncode,
                                                           'stdout': result.stdout, 'stderr': result.stderr}))
    ids = subprocess.check_output(['docker', 'ps', '-aq'], text=True).split()
    containers = json.loads(subprocess.check_output(['docker', 'inspect', *ids], text=True)) if ids else []
    (directory / 'containers.json').write_text(json.dumps(containers, indent=2))
    runtime = {'cmdline': Path('/proc/cmdline').read_text(), 'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text()}
    for path in ('/sys/class/powercap/intel-rapl:0/constraint_0_power_limit_uw',
                 '/sys/class/powercap/intel-rapl:0/constraint_1_power_limit_uw',
                 '/sys/devices/system/cpu/intel_pstate/no_turbo'):
        if Path(path).exists():
            runtime[path] = Path(path).read_text()
    (directory / 'runtime.json').write_text(json.dumps(runtime, indent=2))
    checksums = {}
    for path in directory.iterdir():
        path.chmod(0o600)
        checksums[path.name] = _checksum(path)
    (directory / 'manifest.json').write_text(json.dumps({'created_at': datetime.now(timezone.utc).isoformat(),
                                                       'sha256': checksums}, indent=2))
    (directory / 'manifest.json').chmod(0o600)
    verify_manifest(directory)


def export_snapshot(directory, destination):
    """Export a verified private snapshot for SSH transfer to the invoking user's Mac."""
    if not isinstance(destination, Path) or not destination.is_absolute() or destination.exists():
        raise ValueError('Export must use a new absolute path')
    sudo_uid = os.environ.get('SUDO_UID')
    if sudo_uid is None or not sudo_uid.isdecimal() or int(sudo_uid) == 0:
        raise ValueError('Export requires the original non-root sudo user')
    account = pwd.getpwuid(int(sudo_uid))
    if not destination.parent.resolve().is_relative_to(Path(account.pw_dir).resolve()):
        raise ValueError('Export must stay inside the invoking user home')
    verify_manifest(directory)
    with tarfile.open(destination, 'x:gz') as archive:
        archive.add(directory, arcname='snapshot')
    destination.chmod(0o600)
    os.chown(destination, account.pw_uid, account.pw_gid)
    return _checksum(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--export', type=Path)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    if args.verify:
        verify_manifest(args.directory)
    else:
        capture(args.directory)
    result = {'snapshot': str(args.directory), 'verified': True}
    if args.export:
        result.update(export=str(args.export), export_sha256=export_snapshot(args.directory, args.export))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
