"""Expand the verified unlock to a second GPU without replacing its module, firmware or boot image."""
import argparse
import json
import os
from pathlib import Path
import subprocess

if __package__:
    from .gpu_unlock_boot import _require_root, validate_boot_selection
    from .gpu_unlock_persistent import GRUB, _save, render_target_settings, verify_installation
    from .gpu_unlock_snapshot import _checksum, verify_manifest
else:
    from gpu_unlock_boot import _require_root, validate_boot_selection
    from gpu_unlock_persistent import GRUB, _save, render_target_settings, verify_installation
    from gpu_unlock_snapshot import _checksum, verify_manifest


def extend_targets(current, additional):
    """Extend exactly one selected GPU with a different explicit PCI function."""
    if not isinstance(current, list) or len(current) != 1:
        raise ValueError('Expansion requires exactly one existing GPU')
    combined = [*current, additional]
    render_target_settings(combined)
    return combined


def validate_second_baseline(report, target):
    """Require successful numerical tests on the newly selected GPU, not the already unlocked card."""
    if not isinstance(report, dict) or not isinstance(target, str):
        raise ValueError('Invalid baseline or target')
    if report.get('correctness_passed') is not True or report.get('pci_bus_id') != target:
        raise ValueError('A passing stock benchmark on the second GPU is required')


def _write_change(change, record):
    temporary = change / 'targets-change.tmp'
    temporary.write_text(json.dumps(record, indent=2))
    temporary.replace(change / 'targets-change.json')


def _update_grub(installation, receipt, targets):
    temporary = GRUB.with_suffix('.cfg.pending')
    if temporary.exists():
        raise FileExistsError('A pending GRUB configuration needs investigation')
    temporary.write_text(render_target_settings(targets))
    temporary.chmod(0o644)
    temporary.replace(GRUB)
    receipt['files'][str(GRUB)] = _checksum(GRUB)
    receipt['targets'] = targets
    _save(installation, receipt)
    subprocess.run(['update-grub'], check=True)
    subprocess.run(['grub-script-check', '/boot/grub/grub.cfg'], check=True)


def stage(change, backup, target):
    """Save the current target configuration and prepare the second GPU for the next normal boot."""
    _require_root(change)
    verify_manifest(backup)
    if (change / 'targets-change.json').exists():
        raise FileExistsError('An existing target change must be inspected before staging again')
    installation = Path((change / 'installation-run').read_text())
    receipt = verify_installation(installation)
    current = Path('/sys/module/gpu_unlock/parameters/targets').read_text().strip().split(',')
    if current != [receipt['target']] or GRUB.read_text() != render_target_settings(current):
        raise RuntimeError('Running and saved single-GPU configurations differ')
    targets = extend_targets(current, target)
    device = Path('/sys/bus/pci/devices') / target
    if device.joinpath('vendor').read_text().strip() != '0x10de' or device.joinpath('device').read_text().strip() != '0x2204':
        raise RuntimeError('Additional GPU is not the inspected RTX 3090 model')
    record = {'installation': str(installation), 'backup': str(backup), 'kernel': os.uname().release,
              'previous_targets': current, 'new_targets': targets, 'original_grub': GRUB.read_text(), 'phase': 'preparing'}
    _write_change(change, record)
    _update_grub(installation, receipt, targets)
    record['phase'] = 'staged'
    _write_change(change, record)
    print(json.dumps({'staged_targets': targets, 'running_targets': current, 'rebooted': False}), flush=True)


def _load_change(change):
    _require_root(change)
    record = json.loads((change / 'targets-change.json').read_text())
    if os.uname().release != record['kernel']:
        raise RuntimeError('Kernel changed since staging')
    if extend_targets(record['previous_targets'], record['new_targets'][-1]) != record['new_targets']:
        raise ValueError('Recorded target expansion is invalid')
    installation = Path(record['installation'])
    receipt = verify_installation(installation)
    if receipt['target'] != record['previous_targets'][0]:
        raise ValueError('Original GPU does not match the installation')
    return record, installation, receipt


def _require_idle_boot():
    if subprocess.check_output(['nvidia-smi', '--query-compute-apps=pid', '--format=csv,noheader'], text=True, timeout=20).strip():
        raise RuntimeError('GPU compute consumers must be paused before reboot')
    environment = subprocess.check_output(['grub-editenv', '/boot/grub/grubenv', 'list'], text=True)
    validate_boot_selection(environment)
    subprocess.run(['grub-editenv', '/boot/grub/grubenv', 'unset', 'next_entry'], check=True)


def activate(change):
    """Reboot with both explicit targets only after verifying the second GPU's stock baseline."""
    record, _, _ = _load_change(change)
    if record['phase'] != 'staged' or GRUB.read_text() != render_target_settings(record['new_targets']):
        raise RuntimeError('Target change is not staged consistently')
    running = Path('/sys/module/gpu_unlock/parameters/targets').read_text().strip().split(',')
    if running != record['previous_targets']:
        raise RuntimeError('Running GPU targets changed before activation')
    validate_second_baseline(json.loads((change / 'gpu1-baseline.json').read_text()), record['new_targets'][-1])
    _require_idle_boot()
    record['phase'] = 'reboot-requested'
    _write_change(change, record)
    print('Both explicit GPU targets selected; requesting reboot.', flush=True)
    subprocess.run(['systemctl', 'reboot'], check=True)


def revert(change):
    """Restore the previous GPU 0-only selection while retaining the existing unlock installation."""
    record, installation, receipt = _load_change(change)
    if GRUB.read_text() != render_target_settings(record['new_targets']):
        raise RuntimeError('GRUB selection changed outside this expansion')
    if record['original_grub'] != render_target_settings(record['previous_targets']):
        raise ValueError('Recorded recovery configuration is inconsistent')
    _require_idle_boot()
    _update_grub(installation, receipt, record['previous_targets'])
    record['phase'] = 'reverted'
    _write_change(change, record)
    print('Previous GPU 0-only configuration restored; requesting reboot.', flush=True)
    subprocess.run(['systemctl', 'reboot'], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('stage', 'activate', 'revert'))
    parser.add_argument('change', type=Path)
    parser.add_argument('--backup', type=Path)
    parser.add_argument('--target')
    args = parser.parse_args()
    change = args.change.resolve()
    if args.action == 'stage':
        if args.backup is None or args.target is None:
            parser.error('stage requires --backup and --target')
        stage(change, args.backup, args.target)
    elif args.action == 'activate':
        activate(change)
    else:
        revert(change)


if __name__ == '__main__':
    main()
