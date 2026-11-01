"""Install a user-level macOS service that reconnects the local development API tunnel."""
import argparse
import os
from pathlib import Path
import plistlib
import subprocess
import sys

LABEL = 'com.dentro.dev-api-tunnel'


def tunnel_agent(host, local_port, remote_port, log_directory):
    """Build a loopback-only SSH forwarding service supervised by launchd."""
    if not isinstance(host, str) or not host or host.startswith('-') or any(c.isspace() for c in host):
        raise ValueError('Provide an SSH host or user@host without whitespace.')
    if any(type(port) is not int or not 1 <= port <= 65535 for port in (local_port, remote_port)):
        raise ValueError('Tunnel ports must be between 1 and 65535.')
    if not isinstance(log_directory, Path) or not log_directory.is_absolute():
        raise ValueError('Provide an absolute log directory.')
    return {
        'Label': LABEL,
        'ProgramArguments': ['/usr/bin/ssh', '-nNT',
            '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
            '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=15',
            '-o', 'ServerAliveCountMax=3',
            '-L', f'127.0.0.1:{local_port}:127.0.0.1:{remote_port}', host],
        # SSH must remain in the foreground so launchd observes failures and restarts it.
        'KeepAlive': True, 'RunAtLoad': True, 'ThrottleInterval': 10,
        'ProcessType': 'Background',
        'StandardOutPath': str(log_directory / 'dev-api-tunnel.log'),
        'StandardErrorPath': str(log_directory / 'dev-api-tunnel.error.log'),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True, help='Configured SSH host or user@host; existing keys are used.')
    parser.add_argument('--local-port', type=int, default=18735)
    parser.add_argument('--remote-port', type=int, default=18735)
    args = parser.parse_args()
    if sys.platform != 'darwin':
        parser.error('This installer requires macOS launchd.')
    home = Path.home()
    logs = home / 'Library/Logs/Dentro'
    try:
        agent = tunnel_agent(args.host, args.local_port, args.remote_port, logs)
    except ValueError as error:
        parser.error(str(error))
    path = home / 'Library/LaunchAgents' / (LABEL + '.plist')
    path.parent.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    domain = f'gui/{os.getuid()}'
    if path.exists():
        subprocess.run(['/bin/launchctl', 'bootout', domain, str(path)], check=False, capture_output=True)
    path.write_bytes(plistlib.dumps(agent))
    path.chmod(0o600)
    subprocess.run(['/usr/bin/plutil', '-lint', str(path)], check=True)
    subprocess.run(['/bin/launchctl', 'bootstrap', domain, str(path)], check=True)
    print(f'Installed {path}; logs: {logs}')


if __name__ == '__main__':
    main()
