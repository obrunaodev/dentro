"""Point one running container at a different /opt/dentro release tree, keeping every other setting.

Run on the host, as the user that runs Docker:

    python3 swap_release.py plan CONTAINER RELEASE_DIR [--keep-overlay DEST ...] [--add-mount SRC:DEST ...]
        [--add-arg VALUE ...] [--overlay SRC:DEST ...]
    python3 swap_release.py apply CONTAINER RELEASE_DIR [same options]
    python3 swap_release.py rollback CONTAINER

plan prints the replacement's settings next to the current ones. Environment values are never printed.
apply renames and stops the current container (kept, not removed), creates the replacement under the same
name with only the /opt/dentro mount changed and overlays inside /opt/dentro dropped, checks the result
against the plan, and rolls back by itself if the start or the check fails. --add-mount adds a read-only bind
mount and --add-arg appends one argument to the command, for a release that needs a new input; both show in
the plan. RELEASE_DIR '-' keeps the container's code as it is, /opt/dentro and its overlays included, for a
container without /opt/dentro or one that needs only --overlay, which binds one file read-only over a code file, also
inside /opt/dentro. It refuses a container that
already matches the plan, so running it twice cannot hide the original from rollback. rollback removes the replacement
and restarts the kept container under its old name.

Settings this tool cannot reproduce make it refuse instead of guessing (see UNSUPPORTED).
"""
import json
import os
import subprocess
import sys
import tempfile
import time

KEPT_SUFFIX = '-pre-release'
# The replaced container's full spec, environment values included, so rollback works after the kept container
# is removed. Owner-only, and never printed.
SAVED = os.environ.get('DENTRO_SWAP_DIR') or os.path.expanduser('~/dentro-releases/swaps')
UNSUPPORTED = {
    'Privileged': lambda v: v, 'DeviceRequests': lambda v: v, 'Devices': lambda v: v,
    'PortBindings': lambda v: v, 'PidMode': lambda v: v, 'UsernsMode': lambda v: v,
    'VolumesFrom': lambda v: v, 'Links': lambda v: v, 'Sysctls': lambda v: v,
    'IpcMode': lambda v: v not in (None, '', 'private', 'shareable'),
    'Runtime': lambda v: v not in (None, '', 'runc'),
}


def docker(*args, check=True):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=120)
    if check and result.returncode:
        raise SystemExit(f'docker {args[0]} failed: {result.stderr.strip()[-500:]}')
    return result


def inspect(name):
    return json.loads(docker('inspect', '--type', 'container', name).stdout)[0]


def spec(info):
    """The settings of a container that a replacement must reproduce, in comparable form."""
    config, host = info['Config'], info['HostConfig']
    for key, bad in UNSUPPORTED.items():
        if bad(host.get(key)):
            raise SystemExit(f'Refusing: {info["Name"]} sets HostConfig.{key}, which this tool does not reproduce')
    if config.get('Healthcheck') or config.get('Tty') or config.get('OpenStdin'):
        raise SystemExit(f'Refusing: {info["Name"]} has a health check or a terminal, which this tool does not reproduce')
    mounts = sorted((m['Type'], m.get('Name') or m['Source'], m['Destination'], bool(m['RW']))
                    for m in info['Mounts'] if m['Type'] in ('bind', 'volume'))
    if any(m['Type'] not in ('bind', 'volume', 'tmpfs') for m in info['Mounts']):
        raise SystemExit(f'Refusing: {info["Name"]} has a mount type this tool does not reproduce')
    tmpfs = sorted((host.get('Tmpfs') or {}).items())
    tmpfs += sorted((m['Target'], json.dumps(m.get('TmpfsOptions') or {}, sort_keys=True))
                    for m in host.get('Mounts') or () if m['Type'] == 'tmpfs')
    short_id = info['Id'][:12]
    networks = sorted((name, tuple(sorted(a for a in (net.get('Aliases') or ()) if a != short_id)))
                      for name, net in info['NetworkSettings']['Networks'].items())
    return {
        'image': info['Image'], 'argv': (config.get('Entrypoint') or []) + (config.get('Cmd') or []),
        'user': config.get('User', ''), 'workdir': config.get('WorkingDir', ''),
        'env': sorted(config.get('Env') or []), 'labels': sorted((config.get('Labels') or {}).items()),
        'stop_signal': config.get('StopSignal') or '', 'stop_timeout': config.get('StopTimeout'),
        'mounts': mounts, 'tmpfs': tmpfs, 'read_only': host.get('ReadonlyRootfs', False),
        'cap_add': sorted(host.get('CapAdd') or []), 'cap_drop': sorted(host.get('CapDrop') or []),
        'security_opt': sorted(host.get('SecurityOpt') or []), 'nano_cpus': host.get('NanoCpus', 0),
        'memory': host.get('Memory', 0), 'memory_swap': host.get('MemorySwap', 0),
        'pids_limit': host.get('PidsLimit') or 0, 'restart': (host['RestartPolicy']['Name'],
                                                            host['RestartPolicy'].get('MaximumRetryCount', 0)),
        'log': (host['LogConfig']['Type'], sorted((host['LogConfig'].get('Config') or {}).items())),
        'init': bool(host.get('Init')), 'shm_size': host.get('ShmSize', 0),
        'extra_hosts': sorted(host.get('ExtraHosts') or []), 'dns': sorted(host.get('Dns') or []),
        'group_add': sorted(host.get('GroupAdd') or []),
        'ulimits': sorted((u['Name'], u['Soft'], u['Hard']) for u in host.get('Ulimits') or []),
        'oom_score_adj': host.get('OomScoreAdj', 0), 'networks': networks,
    }


def replacement(current, release, keep, added=(), args=(), overlays=()):
    """The current spec with /opt/dentro pointing at the release (unless release is None), other overlays inside it
    dropped, and the requested read-only mounts, file overlays and command arguments added."""
    if release is not None and (not os.path.isabs(release) or not os.path.isdir(os.path.join(release, 'rebuild'))):
        raise SystemExit('RELEASE_DIR must be an absolute path to a tree that contains rebuild/')
    mounts, found = [], release is None
    for kind, source, destination, rw in current['mounts']:
        if release is None:
            mounts.append((kind, source, destination, rw))
        elif destination == '/opt/dentro':
            if kind != 'bind' or rw:
                raise SystemExit('Refusing: /opt/dentro is not a read-only bind mount')
            mounts.append((kind, release, destination, False))
            found = True
        elif destination.startswith('/opt/dentro/') and destination not in keep:
            continue
        else:
            mounts.append((kind, source, destination, rw))
    if not found:
        raise SystemExit('Refusing: the container has no /opt/dentro mount')
    for source, destination in added:
        taken = {mount[2] for mount in mounts}
        if (not os.path.isabs(source) or not os.path.isdir(source) or not os.path.isabs(destination)
                or destination in taken or destination == '/opt/dentro' or destination.startswith('/opt/dentro/')):
            raise SystemExit(f'Refusing --add-mount {source}:{destination}: needs an existing absolute directory '
                             'and a new absolute destination outside /opt/dentro')
        mounts.append(('bind', source, destination, False))
    labels = dict(current['labels'])
    for source, destination in overlays:
        if (not os.path.isabs(source) or not os.path.isfile(source) or not os.path.isabs(destination)
                or destination in {mount[2] for mount in mounts}):
            raise SystemExit(f'Refusing --overlay {source}:{destination}: needs an existing absolute file and an '
                             'absolute destination no mount uses yet')
        mounts.append(('bind', source, destination, False))
        labels[f'dentro.overlay:{destination}'] = source
    if release is not None:
        labels['dentro.release'] = release
    return dict(current, mounts=sorted(mounts), labels=sorted(labels.items()), argv=current['argv'] + list(args))


def shown(value):
    """A spec as printed: environment variables by name only."""
    return dict(value, env=[item.split('=', 1)[0] for item in value['env']])


def create_args(name, target, env_file):
    s = target
    args = ['create', '--name', name, '--env-file', env_file, '--pull', 'never']
    if s['argv']:
        args += ['--entrypoint', s['argv'][0]]
    if s['user']:
        args += ['--user', s['user']]
    if s['workdir']:
        args += ['--workdir', s['workdir']]
    for key, value in s['labels']:
        args += ['--label', f'{key}={value}']
    if s['stop_signal']:
        args += ['--stop-signal', s['stop_signal']]
    if s['stop_timeout'] is not None:
        args += ['--stop-timeout', str(s['stop_timeout'])]
    for kind, source, destination, rw in s['mounts']:
        args += ['--mount', f'type={kind},src={source},dst={destination}' + ('' if rw else ',readonly')]
    for target_dir, options in s['tmpfs']:
        if options.startswith('{'):
            parsed = json.loads(options)
            extra = (f',tmpfs-size={parsed["SizeBytes"]}' if parsed.get('SizeBytes') else '') + \
                    (f',tmpfs-mode={parsed["Mode"]:o}' if parsed.get('Mode') else '')
            args += ['--mount', f'type=tmpfs,dst={target_dir}{extra}']
        else:
            args += ['--tmpfs', f'{target_dir}:{options}' if options else target_dir]
    if s['read_only']:
        args.append('--read-only')
    args += [x for cap in s['cap_add'] for x in ('--cap-add', cap)]
    args += [x for cap in s['cap_drop'] for x in ('--cap-drop', cap)]
    args += [x for opt in s['security_opt'] for x in ('--security-opt', opt)]
    if s['nano_cpus']:
        args += ['--cpus', str(s['nano_cpus'] / 1e9)]
    if s['memory']:
        args += ['--memory', str(s['memory'])]
    if s['memory_swap']:
        args += ['--memory-swap', str(s['memory_swap'])]
    if s['pids_limit']:
        args += ['--pids-limit', str(s['pids_limit'])]
    policy, retries = s['restart']
    args += ['--restart', f'{policy}:{retries}' if policy == 'on-failure' and retries else policy or 'no']
    log_type, log_options = s['log']
    args += ['--log-driver', log_type] + [x for key, value in log_options for x in ('--log-opt', f'{key}={value}')]
    if s['init']:
        args.append('--init')
    if s['shm_size']:
        args += ['--shm-size', str(s['shm_size'])]
    args += [x for host in s['extra_hosts'] for x in ('--add-host', host)]
    args += [x for server in s['dns'] for x in ('--dns', server)]
    args += [x for group in s['group_add'] for x in ('--group-add', group)]
    args += [x for name_, soft, hard in s['ulimits'] for x in ('--ulimit', f'{name_}={soft}:{hard}')]
    if s['oom_score_adj']:
        args += ['--oom-score-adj', str(s['oom_score_adj'])]
    first, aliases = s['networks'][0]
    args += ['--network', first] + [x for alias in aliases for x in ('--network-alias', alias)]
    return args + [s['image'], *s['argv'][1:]]


def write_env(env):
    if any('\n' in item for item in env):
        raise SystemExit('Refusing: an environment value contains a newline')
    handle, path = tempfile.mkstemp(prefix='dentro-swap-', suffix='.env')
    with os.fdopen(handle, 'w') as out:
        out.write(''.join(item + '\n' for item in env))
    return path


def plan(name, release, keep, added=(), args=(), overlays=()):
    current = spec(inspect(name))
    target = replacement(current, release, keep, added, args, overlays)
    before, after = shown(current), shown(target)
    changed = {}
    for key in current:
        if current[key] != target[key]:
            if isinstance(before[key], list):
                changed[key] = {'removed': [x for x in before[key] if x not in after[key]],
                                'added': [x for x in after[key] if x not in before[key]]}
            else:
                changed[key] = {'from': before[key], 'to': after[key]}
    print(json.dumps({'container': name, 'changes': changed}, indent=1, default=str))
    return current, target


def apply(name, release, keep, added=(), args=(), overlays=()):
    info = inspect(name)
    if info['State']['Status'] != 'running':
        raise SystemExit(f'Refusing: {name} is not running')
    current, target = plan(name, release, keep, added, args, overlays)
    if current == target:
        # A second apply would keep the replacement as the newest copy, and rollback restores the newest.
        raise SystemExit(f'Refusing: {name} already runs {release or "these overlays"}; nothing to apply')
    kept = f'{name}{KEPT_SUFFIX}-{time.strftime("%Y%m%dT%H%M%S")}'
    os.makedirs(SAVED, mode=0o700, exist_ok=True)
    saved = os.path.join(SAVED, kept + '.json')
    with os.fdopen(os.open(saved, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as out:
        json.dump(current, out)
    docker('rename', name, kept)
    docker('stop', kept)
    try:
        env_file = write_env(target['env'])
        try:
            docker('create', *create_args(name, target, env_file)[1:])
        finally:
            os.unlink(env_file)
        for network, aliases in target['networks'][1:]:
            docker('network', 'connect', *[x for alias in aliases for x in ('--alias', alias)], network, name)
        docker('start', name)
        time.sleep(5)
        actual = inspect(name)
        mismatched = sorted(key for key, value in spec(actual).items() if value != target[key])
        if actual['State']['Status'] != 'running' or mismatched:
            raise RuntimeError(f'replacement differs or stopped: {mismatched or actual["State"]["Status"]}')
    except (RuntimeError, SystemExit) as error:
        print(f'apply failed, rolling back: {error}', file=sys.stderr)
        _restore(name, kept)
        raise SystemExit(1)
    print(json.dumps({'replaced': name, 'kept_as': kept, 'saved_spec': saved, 'release': release}))


def _restore(name, kept):
    docker('rm', '-f', name, check=False)
    docker('rename', kept, name)
    docker('start', name)


def rollback(name):
    """Restore the newest kept container, or recreate it from its saved spec if it was removed."""
    prefix = f'{name}{KEPT_SUFFIX}-'
    containers = {line for line in docker('ps', '-a', '--format', '{{.Names}}').stdout.split() if line.startswith(prefix)}
    specs = {f[:-5] for f in os.listdir(SAVED) if f.startswith(prefix) and f.endswith('.json')} if os.path.isdir(SAVED) else set()
    if not containers | specs:
        raise SystemExit(f'Nothing to roll back to for {name}')
    newest = max(containers | specs)
    if newest in containers:
        _restore(name, newest)
        print(json.dumps({'restored': name, 'from': newest}))
        return
    with open(os.path.join(SAVED, newest + '.json')) as handle:
        target = json.load(handle)
    docker('rm', '-f', name, check=False)
    env_file = write_env(target['env'])
    try:
        docker('create', *create_args(name, target, env_file)[1:])
    finally:
        os.unlink(env_file)
    for network, aliases in target['networks'][1:]:
        docker('network', 'connect', *[x for alias in aliases for x in ('--alias', alias)], network, name)
    docker('start', name)
    print(json.dumps({'recreated': name, 'from_saved_spec': newest}))



def main(argv):
    if len(argv) >= 2 and argv[0] == 'rollback':
        return rollback(argv[1])
    if len(argv) < 3 or argv[0] not in ('plan', 'apply'):
        raise SystemExit(__doc__)
    options = {'--keep-overlay': [], '--add-mount': [], '--add-arg': [], '--overlay': []}
    rest = argv[3:]
    if len(rest) % 2 or any(flag not in options for flag in rest[::2]):
        raise SystemExit(__doc__)
    for flag, value in zip(rest[::2], rest[1::2]):
        options[flag].append(value)
    added = [tuple(value.split(':', 1)) for value in options['--add-mount']]
    overlays = [tuple(value.split(':', 1)) for value in options['--overlay']]
    if any(len(pair) != 2 for pair in added + overlays):
        raise SystemExit('--add-mount and --overlay take SRC:DEST')
    release = None if argv[2] == '-' else argv[2]
    (plan if argv[0] == 'plan' else apply)(argv[1], release, options['--keep-overlay'], added, options['--add-arg'],
                                           overlays)


if __name__ == '__main__':
    main(sys.argv[1:])
