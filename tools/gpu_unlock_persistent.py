"""Install the verified one-GPU unlock with stock boot recovery and bounded observation."""
import argparse
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess

if __package__:
    from .gpu_unlock_boot import _require_root, _verify_test_image, validate_boot_selection
    from .gpu_unlock_snapshot import _checksum, verify_manifest
else:
    from gpu_unlock_boot import _require_root, _verify_test_image, validate_boot_selection
    from gpu_unlock_snapshot import _checksum, verify_manifest

COMMIT = '7eb51bccae0a0b7e599e084d971170e9a1e82d0c'
VERSION = '2.0.0'
SOURCE = Path('/usr/src/gpu-unlock-' + VERSION)
FIRMWARE = Path('/usr/lib/firmware/gpu-unlock/610.43.03')
RECOVERY = Path('/boot/dentro-gpu-stock')
MENU = Path('/etc/grub.d/43_dentro_gpu_stock')
GRUB = Path('/etc/default/grub.d/99-dentro-gpu-unlock.cfg')
HOOK = Path('/etc/initramfs-tools/hooks/dentro-gpu-unlock')
LOADER = Path('/etc/initramfs-tools/scripts/init-top/00-dentro-gpu-unlock')
UDEV = Path('/etc/initramfs-tools/scripts/init-top/udev')
UNIT = Path('/etc/systemd/system/dentro-gpu-observer.service')


def render_settings(target):
    """Opt in one PCI function and expose the recovery menu without replacing existing boot options."""
    return render_target_settings([target])


def render_target_settings(targets):
    """Render one or two explicit unique PCI targets; never permit the unrestricted all selector."""
    if not isinstance(targets, list) or not 1 <= len(targets) <= 2:
        raise ValueError('One or two explicit PCI functions are required')
    if any(not isinstance(target, str) or not re.fullmatch(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]', target) for target in targets):
        raise ValueError('Each target must be one PCI function')
    if len(set(targets)) != len(targets):
        raise ValueError('Duplicate PCI targets are not allowed')
    return (f'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT gpu_unlock.targets={",".join(targets)} gpu_unlock.resume=0"\n'
            'GRUB_TIMEOUT_STYLE=menu\nGRUB_TIMEOUT=5\n')


def render_recovery(kernel, root_uuid, cmdline):
    """Keep a bootable copy of the original kernel and initramfs without any unlock arguments."""
    if not all(isinstance(value, str) for value in (kernel, root_uuid, cmdline)):
        raise ValueError('Recovery boot inputs must be text')
    if not re.fullmatch(r'[A-Za-z0-9._+-]+', kernel) or not re.fullmatch(r'[a-fA-F0-9-]{36}', root_uuid):
        raise ValueError('Invalid recovery kernel or root UUID')
    tokens = cmdline.split()
    if any(not re.fullmatch(r'[A-Za-z0-9_./:=,+@%\-]+', token) for token in tokens):
        raise ValueError('Recovery command line needs quoting review')
    if any(token.startswith('gpu_unlock.') for token in tokens) or 'root=UUID=' + root_uuid not in tokens:
        raise ValueError('Recovery requires the original stock command line')
    options = ' '.join(token for token in tokens if not token.startswith('BOOT_IMAGE='))
    return ("#!/bin/sh\ncat <<'DENTRO_STOCK'\n"
            "menuentry 'Stock GPU recovery (unlock disabled)' --id dentro-gpu-stock {\n"
            '  insmod part_msdos\n  insmod ext2\n'
            f'  search --no-floppy --fs-uuid --set=root {root_uuid}\n'
            f'  linux {RECOVERY}/vmlinuz {options}\n'
            f'  initrd {RECOVERY}/initrd.img\n' + '}\nDENTRO_STOCK\n')


def render_hook():
    """Include the module when built for that kernel while allowing older stock kernels to update."""
    return ('#!/bin/sh\nset -eu\ncase ${1:-} in prereqs) exit 0;; esac\n'
            'if ! modinfo -k "$version" gpu_unlock >/dev/null 2>&1; then\n'
            '  echo "W: gpu_unlock is not built for $version; keeping this kernel stock" >&2\n'
            '  exit 0\nfi\n'
            '. /usr/share/initramfs-tools/hook-functions\nmanual_add_modules gpu_unlock\n')


def _save(run, receipt):
    destination = run / 'persistent-install.json'
    temporary = destination.with_suffix('.tmp')
    temporary.write_text(json.dumps(receipt, indent=2))
    temporary.replace(destination)


def _record(run, receipt, destination, *, source=None, text=None, executable=False):
    if destination.exists() or destination.is_symlink():
        raise FileExistsError('Refusing to replace existing host file: ' + str(destination))
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source is not None:
        shutil.copyfile(source, destination)
    else:
        destination.write_text(text)
    destination.chmod(0o755 if executable else 0o644)
    receipt['files'][str(destination)] = _checksum(destination)
    _save(run, receipt)


def _preflight(run, backup, target):
    _require_root(run)
    verify_manifest(backup)
    render_settings(target)
    if (run / 'source-commit').read_text().strip() != COMMIT:
        raise ValueError('Only the successfully tested source revision is allowed')
    sources = json.loads((run / 'module-files.json').read_text())
    for name, expected in sources.items():
        if Path(name).name != name or _checksum(run / 'source/kernel/gpu_unlock' / name) != expected:
            raise ValueError('Module source differs from the reviewed revision: ' + name)
    if Path('/sys/firmware/efi').exists() or os.uname().release != '6.12.10-76061203-generic':
        raise RuntimeError('This installation is restricted to the tested legacy-GRUB kernel')
    if not re.search(r'^GRUB_DEFAULT=0$', Path('/etc/default/grub').read_text(), re.M):
        raise RuntimeError('The normal first kernel entry must remain the default')
    for path in (SOURCE, FIRMWARE, RECOVERY, MENU, GRUB, HOOK, LOADER, UDEV, UNIT, run / 'persistent-install.json'):
        if path.exists() or path.is_symlink():
            raise FileExistsError('Existing installation needs investigation: ' + str(path))
    device = Path('/sys/bus/pci/devices') / target
    if device.joinpath('vendor').read_text().strip() != '0x10de' or device.joinpath('device').read_text().strip() != '0x2204':
        raise RuntimeError('Selected device is not the tested RTX 3090')
    module = run / 'source/kernel/gpu_unlock/gpu_unlock.ko'
    if subprocess.check_output(['modinfo', '-F', 'vermagic', str(module)], text=True).split()[0] != os.uname().release:
        raise RuntimeError('The prepared module does not match the current kernel')
    if subprocess.check_output(['dkms', 'status', '-m', 'gpu-unlock', '-v', VERSION], text=True).strip():
        raise RuntimeError('An existing DKMS installation must not be replaced')
    environment = subprocess.check_output(['grub-editenv', '/boot/grub/grubenv', 'list'], text=True)
    validate_boot_selection(environment)
    assets = json.loads((run / 'artifact-manifest.json').read_text())
    firmware = subprocess.check_output(['modinfo', '-F', 'firmware', str(module)], text=True).splitlines()
    for name in firmware:
        asset = run / 'assets' / Path(name).name
        if not re.fullmatch(r'gpu-unlock/610\.43\.03/[A-Za-z0-9_]+\.bin', name):
            raise ValueError('Unexpected firmware path')
        if _checksum(asset) != assets['assets/' + asset.name]['sha256']:
            raise ValueError('Prepared firmware checksum changed: ' + asset.name)
    return firmware


def _install_payload(run, receipt, firmware):
    for path in sorted((run / 'source/kernel/gpu_unlock').iterdir()):
        if (path.suffix in ('.c', '.h') and not path.name.endswith('.mod.c')) or path.name in ('Kbuild', 'Makefile', 'dkms.conf'):
            _record(run, receipt, SOURCE / path.name, source=path)
    for name in firmware:
        _record(run, receipt, FIRMWARE / Path(name).name, source=run / 'assets' / Path(name).name)
    _record(run, receipt, FIRMWARE / 'NVIDIA-LICENSE', source=run / 'assets/NVIDIA-LICENSE')
    for action in ('add', 'build', 'install'):
        command = ['dkms', action, '-m', 'gpu-unlock', '-v', VERSION]
        if action != 'add':
            command += ['-k', receipt['kernel'], '-j', '2']
        subprocess.run(command, check=True)
        receipt['stage'] = 'dkms-' + action
        _save(run, receipt)


def _install_boot_hooks(run, receipt):
    _record(run, receipt, HOOK, text=render_hook(), executable=True)
    _record(run, receipt, LOADER, source=run / 'source/packaging/boot/initramfs-tools-init-top', executable=True)
    udev = Path('/usr/share/initramfs-tools/scripts/init-top/udev').read_text()
    udev, count = re.subn(r'^PREREQS=""$', 'PREREQS="00-dentro-gpu-unlock"', udev, flags=re.M)
    if count != 1:
        raise RuntimeError('Unexpected udev prerequisites; normal initramfs has not been replaced')
    # Override only the initramfs copy; the distribution's udev file is unchanged.
    _record(run, receipt, UDEV, text=udev, executable=True)


def _install_observer(run, receipt):
    owner = pwd.getpwuid(run.stat().st_uid)
    if owner.pw_uid == 0 or not re.fullmatch(r'/home/[A-Za-z0-9_-]+/dentro-gpu-unlock-persistent/[0-9TZ]+', str(run)):
        raise ValueError('Observer must use the prepared non-root maintenance directory')
    directory = run / 'stability'
    directory.mkdir(mode=0o700)
    os.chown(directory, owner.pw_uid, owner.pw_gid)
    unit = ('[Unit]\nDescription=GPU unlock stability telemetry\nAfter=gpu-clocks.service\n'
            '[Service]\nType=simple\n'
            f'User={owner.pw_name}\nGroup={owner.pw_gid}\n'
            f'ExecStart=/usr/bin/python3 {run}/gpu_unlock_observer.py --directory {directory}\n'
            'Restart=on-failure\nRestartSec=10\nNoNewPrivileges=true\nProtectSystem=strict\n'
            f'ProtectHome=read-only\nReadWritePaths={directory}\nPrivateTmp=true\n'
            'MemoryMax=128M\nCPUQuota=5%\n[Install]\nWantedBy=multi-user.target\n')
    _record(run, receipt, UNIT, text=unit)


def install(run, backup, target):
    """Stage persistent boot support without stopping workloads, loading the module or rebooting."""
    firmware = _preflight(run, backup, target)
    kernel = os.uname().release
    image = Path('/boot/initrd.img-' + kernel)
    root_uuid = subprocess.check_output(['findmnt', '-no', 'UUID', '/'], text=True).strip()
    menu = render_recovery(kernel, root_uuid, Path('/proc/cmdline').read_text())
    receipt = {'kernel': kernel, 'target': target, 'backup': str(backup), 'files': {}, 'stage': 'starting',
               'original_initrd_sha256': _checksum(image), 'original_kernel_sha256': _checksum(Path('/boot/vmlinuz-' + kernel))}
    _save(run, receipt)
    _record(run, receipt, RECOVERY / 'vmlinuz', source=Path('/boot/vmlinuz-' + kernel))
    _record(run, receipt, RECOVERY / 'initrd.img', source=image)
    _record(run, receipt, MENU, text=menu, executable=True)
    subprocess.run(['update-grub'], check=True)
    _install_payload(run, receipt, firmware)
    _install_boot_hooks(run, receipt)
    _install_observer(run, receipt)
    candidate = run / 'persistent-initrd.img'
    with (run / 'initramfs-build.log').open('w') as log:
        subprocess.run(['mkinitramfs', '-o', str(candidate), kernel], stdout=log, stderr=subprocess.STDOUT, check=True)
    _verify_test_image(run, candidate, firmware)
    receipt['installed_initrd_sha256'] = _checksum(candidate)
    receipt['stage'] = 'image-ready'
    _save(run, receipt)
    temporary = image.with_name('.dentro-gpu-initrd.tmp')
    if temporary.exists():
        raise FileExistsError('Temporary boot image needs investigation')
    shutil.copyfile(candidate, temporary)
    temporary.replace(image)
    _record(run, receipt, GRUB, text=render_settings(target))
    subprocess.run(['update-grub'], check=True)
    subprocess.run(['grub-script-check', '/boot/grub/grub.cfg'], check=True)
    receipt['stage'] = 'installed'
    _save(run, receipt)
    previous = Path((run / 'previous-run').read_text()) / 'baseline.json'
    shutil.copyfile(previous, run / 'previous-baseline.json')
    (run / 'previous-baseline.json').chmod(0o644)
    verify_installation(run)
    print(json.dumps({'installed': True, 'active_after_reboot': True, 'target': target, 'rebooted': False}), flush=True)


def verify_installation(run):
    """Verify recorded boot and managed-file hashes without changing any host configuration."""
    _require_root(run)
    receipt = json.loads((run / 'persistent-install.json').read_text())
    if receipt['kernel'] != os.uname().release or receipt['stage'] != 'installed':
        raise RuntimeError('Installation is incomplete or the running kernel changed')
    for name, expected in receipt['files'].items():
        if _checksum(Path(name)) != expected:
            raise RuntimeError('Managed file changed: ' + name)
    if _checksum(Path('/boot/initrd.img-' + receipt['kernel'])) != receipt['installed_initrd_sha256']:
        raise RuntimeError('Installed initramfs changed')
    if _checksum(Path('/boot/vmlinuz-' + receipt['kernel'])) != receipt['original_kernel_sha256']:
        raise RuntimeError('Installed kernel changed')
    return receipt


def activate(run):
    """Reboot into the installed configuration only with a passing baseline and no GPU workloads."""
    receipt = verify_installation(run)
    baseline = json.loads((run / 'baseline.json').read_text())
    if not baseline['correctness_passed'] or baseline['pci_bus_id'] != receipt['target']:
        raise RuntimeError('A passing stock baseline for the selected GPU is required')
    if subprocess.check_output(['nvidia-smi', '--query-compute-apps=pid', '--format=csv,noheader'], text=True).strip():
        raise RuntimeError('GPU workloads must be stopped before activation')
    if any(token.startswith('gpu_unlock.') for token in Path('/proc/cmdline').read_text().split()):
        raise RuntimeError('Unlock is already active')
    environment = subprocess.check_output(['grub-editenv', '/boot/grub/grubenv', 'list'], text=True)
    validate_boot_selection(environment)
    subprocess.run(['grub-editenv', '/boot/grub/grubenv', 'unset', 'next_entry'], check=True)
    # Reload only in the GPU maintenance window; legacy contexts are absent.
    subprocess.run(['systemctl', 'daemon-reload'], check=True)
    subprocess.run(['systemctl', 'enable', 'dentro-gpu-observer.service'], check=True)
    print('Persistent GPU 0 unlock prepared; requesting reboot.', flush=True)
    subprocess.run(['systemctl', 'reboot'], check=True)


def refresh_hook(run):
    """Update only the verified build hook without rebuilding boot images or touching running services."""
    receipt = verify_installation(run)
    HOOK.write_text(render_hook())
    HOOK.chmod(0o755)
    receipt['files'][str(HOOK)] = _checksum(HOOK)
    _save(run, receipt)
    print(json.dumps({'hook_updated': True, 'running_services_changed': False, 'reboot_required': False}))


def rollback(run):
    """Remove this installation's verified files and restore the saved stock initramfs before reboot."""
    _require_root(run)
    receipt = json.loads((run / 'persistent-install.json').read_text())
    kernel = receipt['kernel']
    if kernel != os.uname().release:
        raise RuntimeError('Kernel changed; preserve recovery files for a version-specific rollback')
    allowed_roots = (SOURCE, FIRMWARE, RECOVERY)
    allowed_files = (MENU, GRUB, HOOK, LOADER, UDEV, UNIT)
    for name, expected in receipt['files'].items():
        path = Path(name)
        if path not in allowed_files and not any(path.is_relative_to(root) for root in allowed_roots):
            raise ValueError('Unrecognized managed path')
        if _checksum(path) != expected:
            raise RuntimeError('Managed file changed; rollback stopped before removal: ' + name)
    image = Path('/boot/initrd.img-' + kernel)
    expected_images = [receipt['original_initrd_sha256']]
    if 'installed_initrd_sha256' in receipt:
        expected_images.append(receipt['installed_initrd_sha256'])
    if _checksum(image) not in expected_images:
        raise RuntimeError('Normal initramfs changed outside this installation')
    environment = subprocess.check_output(['grub-editenv', '/boot/grub/grubenv', 'list'], text=True)
    validate_boot_selection(environment)
    if subprocess.check_output(['nvidia-smi', '--query-compute-apps=pid', '--format=csv,noheader'], text=True).strip():
        raise RuntimeError('Pause GPU workloads before rollback and its systemd reload')
    if str(UNIT) in receipt['files']:
        subprocess.run(['systemctl', 'disable', '--now', 'dentro-gpu-observer.service'], check=True)
    for path in (GRUB, HOOK, LOADER, UDEV):
        if str(path) in receipt['files']:
            path.unlink()
    status = subprocess.check_output(['dkms', 'status', '-m', 'gpu-unlock', '-v', VERSION], text=True)
    if status.strip():
        subprocess.run(['dkms', 'remove', '-m', 'gpu-unlock', '-v', VERSION, '--all'], check=True)
    if str(RECOVERY / 'initrd.img') in receipt['files']:
        shutil.copyfile(RECOVERY / 'initrd.img', image)
    if _checksum(image) != receipt['original_initrd_sha256']:
        raise RuntimeError('Stock initramfs restoration failed; recovery files retained')
    for name in receipt['files']:
        path = Path(name)
        if path not in (GRUB, HOOK, LOADER, UDEV) and not path.is_relative_to(RECOVERY):
            path.unlink()
    subprocess.run(['grub-editenv', '/boot/grub/grubenv', 'unset', 'next_entry'], check=True)
    subprocess.run(['update-grub'], check=True)
    subprocess.run(['grub-script-check', '/boot/grub/grub.cfg'], check=True)
    for name in receipt['files']:
        if Path(name).is_relative_to(RECOVERY):
            Path(name).unlink()
    for folder in (SOURCE, FIRMWARE, RECOVERY):
        if folder.exists():
            folder.rmdir()
    subprocess.run(['systemctl', 'daemon-reload'], check=True)
    receipt['stage'] = 'removed'
    _save(run, receipt)
    print('Persistent unlock removed; requesting normal reboot.', flush=True)
    subprocess.run(['systemctl', 'reboot'], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('install', 'verify', 'activate', 'refresh-hook', 'rollback'))
    parser.add_argument('run', type=Path)
    parser.add_argument('--backup', type=Path)
    parser.add_argument('--target')
    args = parser.parse_args()
    run = args.run.resolve()
    if args.action == 'install':
        if args.backup is None or args.target is None:
            parser.error('install requires --backup and --target')
        install(run, args.backup, args.target)
    elif args.action == 'verify':
        print(json.dumps(verify_installation(run)))
    elif args.action == 'activate':
        activate(run)
    elif args.action == 'refresh-hook':
        refresh_hook(run)
    else:
        rollback(run)


if __name__ == '__main__':
    main()
