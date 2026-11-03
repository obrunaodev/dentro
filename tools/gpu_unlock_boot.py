"""Prepare an isolated GRUB test image without installing packages or replacing stock boot files."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

if __package__:
    from .gpu_unlock_snapshot import _checksum, verify_manifest
else:
    from gpu_unlock_snapshot import _checksum, verify_manifest

ENTRY_ID = 'dentro-gpu-unlock-test'
CUSTOM = Path('/etc/grub.d/43_dentro_gpu_unlock_test')


def render_entry(kernel, root_uuid, cmdline, target, image):
    """Restrict the temporary boot entry to one PCI function and preserve existing root options."""
    if not all(isinstance(value, str) for value in (kernel, root_uuid, cmdline, target, image)):
        raise ValueError('Boot entry values must be strings')
    if not re.fullmatch(r'[A-Za-z0-9._+-]+', kernel) or not re.fullmatch(r'[a-fA-F0-9-]{36}', root_uuid):
        raise ValueError('Invalid kernel or root filesystem UUID')
    if not re.fullmatch(r'[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]', target):
        raise ValueError('Exactly one PCI function is required')
    if image != '/boot/initrd.img-' + kernel + '-dentro-gpu-unlock-test':
        raise ValueError('Unexpected test image path')
    tokens = cmdline.split()
    if any(not re.fullmatch(r'[A-Za-z0-9_./:=,+@%\-]+', token) for token in tokens):
        raise ValueError('Kernel command line needs manual quoting review')
    if any(token.startswith('gpu_unlock.') for token in tokens):
        raise ValueError('An existing unlock configuration cannot be used as the stock baseline')
    if 'root=UUID=' + root_uuid not in tokens:
        raise ValueError('Root filesystem does not match the running kernel command line')
    options = ' '.join(token for token in tokens if not token.startswith(('BOOT_IMAGE=', 'panic=')))
    return (f"menuentry 'Dentro GPU unlock test (one GPU only)' --id {ENTRY_ID} {{\n"
            '  insmod part_msdos\n  insmod ext2\n'
            f'  search --no-floppy --fs-uuid --set=root {root_uuid}\n'
            f'  linux /boot/vmlinuz-{kernel} {options} gpu_unlock.targets={target} gpu_unlock.resume=0 panic=30\n'
            f'  initrd {image}\n' + '}\n')


def _require_root(run):
    if not isinstance(run, Path) or not run.is_absolute() or not run.is_dir():
        raise ValueError('A prepared absolute maintenance directory is required')
    if os.geteuid() != 0:
        raise PermissionError('This boot preparation stage requires root')


def _write_executable(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(0o755)


def _prepare_initramfs(run, kernel, module):
    config = run / 'initramfs-test-config'
    shutil.copytree('/etc/initramfs-tools', config, symlinks=True)
    firmware = subprocess.check_output(['modinfo', '-F', 'firmware', str(module)], text=True).splitlines()
    hook = '#!/bin/sh\nset -eu\ncase ${1:-} in prereqs) exit 0;; esac\n'
    folder = '/lib/modules/' + kernel + '/extra'
    hook += f'mkdir -p "$DESTDIR{folder}"\ncp -- {shlex.quote(str(module))} "$DESTDIR{folder}/gpu_unlock.ko"\n'
    for name in firmware:
        if not re.fullmatch(r'gpu-unlock/[0-9.]+/[A-Za-z0-9_]+\.bin', name):
            raise ValueError('Unexpected firmware dependency')
        asset = run / 'assets' / Path(name).name
        if not asset.is_file():
            raise ValueError('Missing firmware: ' + name)
        hook += f'mkdir -p "$DESTDIR/lib/firmware/{Path(name).parent}"\n'
        hook += f'cp -- {shlex.quote(str(asset))} "$DESTDIR/lib/firmware/{name}"\n'
    _write_executable(config / 'hooks/dentro-gpu-unlock', hook)
    loader = (run / 'source/packaging/boot/initramfs-tools-init-top').read_text()
    _write_executable(config / 'scripts/init-top/00-dentro-gpu-unlock', loader)
    udev = Path('/usr/share/initramfs-tools/scripts/init-top/udev').read_text()
    udev, count = re.subn(r'^PREREQS=""$', 'PREREQS="00-dentro-gpu-unlock"', udev, flags=re.M)
    if count != 1:
        raise ValueError('Existing udev boot prerequisites need manual review')
    # Enforce ordering inside this test image; leave the host udev script untouched.
    _write_executable(config / 'scripts/init-top/udev', udev)
    return config, firmware


def _verify_test_image(run, image, firmware):
    unpacked = run / 'verified-test-initramfs'
    subprocess.run(['unmkinitramfs', str(image), str(unpacked)], check=True)
    orders = list(unpacked.glob('**/scripts/init-top/ORDER'))
    if len(orders) != 1:
        raise RuntimeError('Test image has no unique init-top execution order')
    order = orders[0].read_text()
    if order.index('/scripts/init-top/00-dentro-gpu-unlock ') > order.index('/scripts/init-top/udev '):
        raise RuntimeError('Unlock must execute before udev starts NVIDIA')
    main = orders[0].parents[2]
    for name in firmware:
        if not (main / 'lib/firmware' / name).is_file():
            raise RuntimeError('Firmware not present in test boot image: ' + name)
    if not list(main.glob('lib/modules/*/extra/gpu_unlock.ko')):
        raise RuntimeError('Unlock module not present in test boot image')


def prepare(run, backup, target):
    """Create and inspect a separate boot image before registering an unselected GRUB entry."""
    _require_root(run)
    verify_manifest(backup)
    if Path('/sys/firmware/efi').exists():
        raise RuntimeError('This helper is restricted to the inspected legacy-GRUB host')
    if not re.search(r'^GRUB_DEFAULT=0$', Path('/etc/default/grub').read_text(), re.M):
        raise RuntimeError('The normal GRUB default must remain entry zero')
    device = Path('/sys/bus/pci/devices') / target
    if device.joinpath('vendor').read_text().strip() != '0x10de' or device.joinpath('device').read_text().strip() != '0x2204':
        raise RuntimeError('The selected PCI function is not the inspected RTX 3090 model')
    kernel = os.uname().release
    module = run / 'source/kernel/gpu_unlock/gpu_unlock.ko'
    if subprocess.check_output(['modinfo', '-F', 'vermagic', str(module)], text=True).split()[0] != kernel:
        raise RuntimeError('Module was not built for the running kernel')
    root_uuid = subprocess.check_output(['findmnt', '-no', 'UUID', '/'], text=True).strip()
    image = Path('/boot/initrd.img-' + kernel + '-dentro-gpu-unlock-test')
    menu = render_entry(kernel, root_uuid, Path('/proc/cmdline').read_text(), target, str(image))
    if CUSTOM.exists() or image.exists() or (run / 'boot-prepare.json').exists():
        raise RuntimeError('An existing test boot must be inspected before preparing another')
    stock = {str(path): _checksum(path) for path in (Path('/boot/vmlinuz-' + kernel), Path('/boot/initrd.img-' + kernel))}
    config, firmware = _prepare_initramfs(run, kernel, module)
    with (run / 'initramfs-build.log').open('w') as log:
        subprocess.run(['mkinitramfs', '-d', str(config), '-o', str(image), kernel], stdout=log, stderr=subprocess.STDOUT, check=True)
    _verify_test_image(run, image, firmware)
    receipt = {'kernel': kernel, 'target': target, 'stock_sha256': stock, 'image': str(image),
               'image_sha256': _checksum(image), 'module_sha256': _checksum(module), 'backup': str(backup)}
    (run / 'boot-prepare.json').write_text(json.dumps(receipt, indent=2))
    _write_executable(CUSTOM, '#!/bin/sh\ncat <<\'DENTRO_TEST_ENTRY\'\n' + menu + 'DENTRO_TEST_ENTRY\n')
    receipt['custom_sha256'] = _checksum(CUSTOM)
    (run / 'boot-prepare.json').write_text(json.dumps(receipt, indent=2))
    subprocess.run(['update-grub'], check=True)
    subprocess.run(['grub-script-check', '/boot/grub/grub.cfg'], check=True)
    verify_stock(run)
    print(json.dumps({'prepared': True, 'entry_id': ENTRY_ID, 'target': target, 'selected': False, 'rebooted': False}))


def verify_stock(run):
    """Require original kernel/initrd checksums and the exact prepared test image before reboot."""
    if not isinstance(run, Path):
        raise ValueError('Invalid maintenance directory')
    receipt = json.loads((run / 'boot-prepare.json').read_text())
    if (not re.fullmatch(r'[A-Za-z0-9._+-]+', receipt['kernel'])
            or receipt['image'] != '/boot/initrd.img-' + receipt['kernel'] + '-dentro-gpu-unlock-test'):
        raise ValueError('Invalid recorded test image')
    for name, expected in receipt['stock_sha256'].items():
        if _checksum(Path(name)) != expected:
            raise RuntimeError('Stock boot image changed: ' + name)
    if _checksum(Path(receipt['image'])) != receipt['image_sha256']:
        raise RuntimeError('Test boot image changed')
    if _checksum(CUSTOM) != receipt['custom_sha256']:
        raise RuntimeError('Test GRUB entry changed')
    return receipt


def validate_boot_selection(environment):
    """Allow an unset, consumed or trial selection without overwriting another scheduled boot."""
    if not isinstance(environment, str):
        raise ValueError('GRUB environment must be text')
    selections = [line.partition('=')[2] for line in environment.splitlines() if line.startswith('next_entry=')]
    # GRUB consumes a one-time boot by saving an empty value, not removing the key.
    if len(selections) > 1 or any(value not in ('', ENTRY_ID) for value in selections):
        raise RuntimeError('A different one-time boot selection must not be overwritten')


def boot_test(run):
    """Arm one test boot only after baseline verification and all GPU consumers have stopped."""
    _require_root(run)
    receipt = verify_stock(run)
    baseline = json.loads((run / 'baseline.json').read_text())
    if not baseline.get('correctness_passed') or baseline.get('pci_bus_id') != receipt['target']:
        raise RuntimeError('A passing stock benchmark on the intended GPU is required')
    gpu_processes = subprocess.check_output(['nvidia-smi', '--query-compute-apps=pid', '--format=csv,noheader'], text=True).strip()
    if gpu_processes:
        raise RuntimeError('GPU consumers must be stopped before the test reboot')
    if any(token.startswith('gpu_unlock.') for token in Path('/proc/cmdline').read_text().split()):
        raise RuntimeError('Already running a GPU test boot')
    environment = subprocess.check_output(['grub-editenv', '/boot/grub/grubenv', 'list'], text=True)
    validate_boot_selection(environment)
    subprocess.run(['grub-reboot', ENTRY_ID], check=True)
    environment = subprocess.check_output(['grub-editenv', '/boot/grub/grubenv', 'list'], text=True)
    if 'next_entry=' + ENTRY_ID not in environment.splitlines():
        raise RuntimeError('GRUB did not save the one-time test selection')
    print('One-time GPU test selected; requesting reboot.', flush=True)
    subprocess.run(['systemctl', 'reboot'], check=True)


def rollback(run):
    """Remove only verified test boot artifacts and return the next boot to the normal configuration."""
    _require_root(run)
    receipt = verify_stock(run)
    environment = subprocess.check_output(['grub-editenv', '/boot/grub/grubenv', 'list'], text=True)
    validate_boot_selection(environment)
    subprocess.run(['grub-editenv', '/boot/grub/grubenv', 'unset', 'next_entry'], check=True)
    CUSTOM.unlink()
    subprocess.run(['update-grub'], check=True)
    subprocess.run(['grub-script-check', '/boot/grub/grub.cfg'], check=True)
    Path(receipt['image']).unlink()
    receipt['rolled_back'] = True
    (run / 'boot-rollback.json').write_text(json.dumps(receipt, indent=2))
    test_boot = any(token.startswith('gpu_unlock.') for token in Path('/proc/cmdline').read_text().split())
    print(json.dumps({'normal_boot_restored': True, 'requires_normal_reboot': test_boot}), flush=True)
    if test_boot:
        subprocess.run(['systemctl', 'reboot'], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'verify', 'boot-test', 'rollback'))
    parser.add_argument('run', type=Path)
    parser.add_argument('--backup', type=Path)
    parser.add_argument('--target')
    args = parser.parse_args()
    run = args.run.resolve()
    if args.action == 'prepare':
        if args.backup is None or args.target is None:
            parser.error('prepare requires --backup and --target')
        prepare(run, args.backup, args.target)
    elif args.action == 'verify':
        print(json.dumps(verify_stock(run)))
    elif args.action == 'boot-test':
        boot_test(run)
    else:
        rollback(run)


if __name__ == '__main__':
    main()
