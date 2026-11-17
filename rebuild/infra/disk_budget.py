"""Check explicit VPS disk reserves against read-only filesystem and quota evidence."""
import argparse
from dataclasses import asdict, dataclass
import json
import os
import re
import stat
import time


ROLES = ('postgres_data', 'postgres_wal', 'docker_storage', 'backup_scratch')
MAX_CONFIG_BYTES = 32 * 1024
MAX_COUNT = (1 << 63) - 1
MAX_INTERVAL = (1 << 31) - 1
MAX_QUOTAS = 16


@dataclass(frozen=True)
class Space:
    bytes: int
    inodes: int


@dataclass(frozen=True)
class Reserve:
    measured_at: int
    required: Space


@dataclass(frozen=True)
class Location:
    role: str
    directory: str
    device: int
    quotas: tuple[str, ...]


@dataclass(frozen=True)
class Quota:
    sampled_at: int
    available: Space
    reserve: Reserve


@dataclass(frozen=True)
class Policy:
    sample_max_age_seconds: int
    policy_max_age_seconds: int
    locations: tuple[Location, ...]
    devices: dict[int, Reserve]
    quotas: dict[str, Quota]


@dataclass(frozen=True)
class Sample:
    sampled_at: int
    locations: tuple[Location, ...]
    devices: dict[int, Space]


class StorageUnavailable(Exception):
    """Carry a sanitized storage role and reason when no usable sample can be produced."""


def _record(value, fields):
    if type(value) is not dict or value.keys() != set(fields):
        raise ValueError('Invalid disk policy fields')
    return value


def _integer(value, low=0, high=MAX_COUNT):
    if type(value) is not int or not low <= value <= high:
        raise ValueError('Disk policy number outside bounds')
    return value


def _space(value, minimum=0):
    _record(value, ('bytes', 'inodes'))
    return Space(_integer(value['bytes'], minimum), _integer(value['inodes'], minimum))


def _reserve(value):
    _record(value, ('measured_at', 'overlap_peak', 'floor', 'replay_days', 'backup_days',
                    'replay_daily_growth', 'backup_daily_growth'))
    peak, floor = _space(value['overlap_peak']), _space(value['floor'], 1)
    replay_days = _integer(value['replay_days'], 1, MAX_INTERVAL)
    backup_days = _integer(value['backup_days'], 1, MAX_INTERVAL)
    replay, backup = _space(value['replay_daily_growth']), _space(value['backup_daily_growth'])
    required = Space(
        _integer(peak.bytes + floor.bytes + replay.bytes * replay_days + backup.bytes * backup_days),
        _integer(peak.inodes + floor.inodes + replay.inodes * replay_days + backup.inodes * backup_days),
    )
    return Reserve(_integer(value['measured_at'], 1), required)


def _location(role, value):
    _record(value, ('directory', 'device', 'quotas'))
    directory, quotas = value['directory'], value['quotas']
    if (type(directory) is not str or not 1 <= len(directory) <= 1024
            or not os.path.isabs(directory) or os.path.normpath(directory) != directory
            or any(ord(character) < 32 or 0x7f <= ord(character) <= 0x9f
                   or 0xd800 <= ord(character) <= 0xdfff for character in directory)):
        raise ValueError('Storage role requires an absolute normalized directory')
    if (type(quotas) is not list or len(quotas) > MAX_QUOTAS
            or any(type(name) is not str or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,47}', name)
                   for name in quotas)
            or len(quotas) != len(set(quotas))):
        raise ValueError('Invalid storage role quota domains')
    return Location(role, directory, _integer(value['device']), tuple(sorted(quotas)))


def _quota(name, value, locations):
    if len({row.device for row in locations if name in row.quotas}) != 1:
        raise ValueError('A quota domain must belong to one device')
    _record(value, ('sampled_at', 'available', 'reserve'))
    return Quota(_integer(value['sampled_at'], 1), _space(value['available']), _reserve(value['reserve']))


def parse_policy(value: object) -> Policy:
    """Validate exact role coverage, device grouping and every declared quota domain."""
    _record(value, ('schema_version', 'sample_max_age_seconds', 'policy_max_age_seconds',
                    'paths', 'devices', 'quotas'))
    _integer(value['schema_version'], 1, 1)
    paths = _record(value['paths'], ROLES)
    locations = tuple(_location(role, paths[role]) for role in ROLES)
    device_ids = sorted({row.device for row in locations})
    quota_ids = sorted({quota for row in locations for quota in row.quotas})
    if len(quota_ids) > MAX_QUOTAS:
        raise ValueError('Too many quota domains')
    devices = _record(value['devices'], map(str, device_ids))
    quotas = _record(value['quotas'], quota_ids)
    return Policy(
        _integer(value['sample_max_age_seconds'], 1, MAX_INTERVAL),
        _integer(value['policy_max_age_seconds'], 1, MAX_INTERVAL),
        locations,
        {device: _reserve(devices[str(device)]) for device in device_ids},
        {name: _quota(name, quotas[name], locations) for name in quota_ids},
    )


def _unique_keys(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError('Duplicate disk policy keys')
    return value


def load_policy(path: str | os.PathLike[str]) -> Policy:
    """Read one bounded regular JSON file, rejecting device files, links, sockets and pipes."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_CONFIG_BYTES:
            raise ValueError('Disk policy must be a small regular file')
        raw = stream.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError('Disk policy exceeds byte limit')
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_keys)
    except RecursionError as error:
        raise ValueError('Disk policy exceeds nesting limit') from error
    return parse_policy(value)


def _observe(location):
    try:
        # Compare the descriptor's device and capacity so a moved path cannot mix two observations.
        # PostgreSQL WAL may be moved via symlink. Inspect the actual target.
        descriptor = os.open(location.directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            device = os.fstat(descriptor).st_dev
            usage = os.fstatvfs(descriptor)
        finally:
            os.close(descriptor)
    except OSError as error:
        raise StorageUnavailable(location.role, 'path_unavailable') from error
    if device != location.device:
        raise StorageUnavailable(location.role, 'device_mismatch')
    if usage.f_flag & os.ST_RDONLY:
        raise StorageUnavailable(location.role, 'read_only_mount')
    if not (0 < usage.f_frsize and 0 <= usage.f_bavail <= usage.f_blocks
            and 0 < usage.f_files and 0 <= usage.f_favail <= usage.f_files):
        raise StorageUnavailable(location.role, 'unusable_filesystem_counters')
    space = Space(usage.f_bavail * usage.f_frsize, usage.f_favail)
    if space.bytes > MAX_COUNT or space.inodes > MAX_COUNT:
        raise StorageUnavailable(location.role, 'unusable_filesystem_counters')
    return space


def sample(policy: Policy) -> Sample:
    """Sample effective blocks and inodes, grouping shared storage by verified device."""
    sampled_at = int(time.time())
    devices = {}
    for location in policy.locations:
        free = _observe(location)
        if location.device in devices:
            prior = devices[location.device]
            free = Space(min(free.bytes, prior.bytes), min(free.inodes, prior.inodes))
        devices[location.device] = free
    return Sample(sampled_at, policy.locations, devices)


def _fresh(sampled_at, now, max_age):
    return 0 <= now - sampled_at <= max_age


def _check(kind, identity, roles, available, reserve, *, now, policy_age, quota_fresh=True):
    if not quota_fresh:
        status = 'stale_quota_evidence'
    elif not _fresh(reserve.measured_at, now, policy_age):
        status = 'stale_reserve_evidence'
    elif available.bytes <= reserve.required.bytes or available.inodes <= reserve.required.inodes:
        status = 'insufficient_headroom'
    else:
        status = 'headroom_available'
    return {'kind': kind, 'id': identity, 'roles': roles, 'available': asdict(available),
            'required': asdict(reserve.required), 'reserve_measured_at': reserve.measured_at,
            'status': status}


def _hold(reason, **details):
    return {'optional_admissions': False, 'status': reason, **details}


def evaluate(policy: Policy, evidence: Sample | None, *, now: int) -> dict[str, object]:
    """Evaluate a fresh complete sample against every device and independent quota reserve."""
    _integer(now, 1)
    if evidence is None:
        return _hold('missing_sample')
    if not _fresh(evidence.sampled_at, now, policy.sample_max_age_seconds):
        return _hold('stale_sample', sampled_at=evidence.sampled_at)
    if evidence.locations != policy.locations or evidence.devices.keys() != policy.devices.keys():
        return _hold('sample_topology_mismatch', sampled_at=evidence.sampled_at)
    checks = []
    for device, reserve in policy.devices.items():
        roles = [row.role for row in policy.locations if row.device == device]
        checks.append(_check('device', device, roles, evidence.devices[device], reserve,
                             now=now, policy_age=policy.policy_max_age_seconds))
    for name, quota in policy.quotas.items():
        roles = [row.role for row in policy.locations if name in row.quotas]
        check = _check('quota', name, roles, quota.available, quota.reserve, now=now,
                       policy_age=policy.policy_max_age_seconds,
                       quota_fresh=_fresh(quota.sampled_at, now, policy.sample_max_age_seconds))
        check['sampled_at'] = quota.sampled_at
        checks.append(check)
    allowed = all(check['status'] == 'headroom_available' for check in checks)
    return {'optional_admissions': allowed, 'status': 'headroom_available' if allowed else 'hold',
            'sampled_at': evidence.sampled_at, 'checks': checks}


def main():
    """Print a role-only decision without modifying any path, database or daemon."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', required=True)
    args = parser.parse_args()
    try:
        policy = load_policy(args.policy)
        report = evaluate(policy, sample(policy), now=int(time.time()))
    except (OSError, ValueError):
        report = _hold('invalid_policy')
    except StorageUnavailable as error:
        role, reason = error.args
        report = _hold(reason, role=role)
    print(json.dumps(report, sort_keys=True))
    return 0 if report['optional_admissions'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
