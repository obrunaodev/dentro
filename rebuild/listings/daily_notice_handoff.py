"""Keep a bounded acquisition receipt for a settled daily gazette export."""
from datetime import date
from errno import EEXIST, ENOTEMPTY
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from rebuild.blind.handoff_directory_week import run_directories, validate_configuration
from rebuild.blind.handoff_transport import scoped_fetcher
from rebuild.blind.handoff_trust import validate_policy
from rebuild.transport.http import PublicHTTPS
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest
from rebuild.listings import range_handoff
from rebuild.transport.http import issuer_contexts


VERSION = 1
NOTICE_VERSION = 3
DIRECTORY_VERSION = 3
BUDGET_SECONDS = 45


def _read_config(path):
    with path.open('rb') as stream:
        raw = stream.read(256 * 1024 + 1)
    if not 0 < len(raw) <= 256 * 1024:
        raise ValueError('Bounded handoff policy required')
    return decode(raw)


def load_policy(path):
    """Read the reviewed acquisition policy installed by the service operator."""
    policy = _read_config(path)
    validate_policy(policy)
    return policy


def load_federal_directories(path):
    """Load reviewed federal institution roots from the operator's policy file."""
    configuration = _read_config(path)
    validate_configuration(configuration)
    if any(root['lane'] != 'federal' for root in configuration['roots']):
        raise ValueError('Federal institution root configuration required')
    return configuration


def federal_transport(configuration, issuer_file):
    """Apply approved TLS intermediates only to their federal directory hosts."""
    policy = configuration['policy']
    hosts = {urlsplit(scope['url']).hostname for scope in policy['scopes']}
    contexts = issuer_contexts(issuer_file, hosts)

    def connection(host, **options):
        return PublicHTTPS(host, context=contexts.get(host), **options)

    return scoped_fetcher(policy, connection_factory=connection)


def _read_receipt(final, identity):
    receipt = decode((final / 'receipt.json').read_bytes())
    if not isinstance(receipt, dict) or any(receipt.get(key) != value for key, value in identity.items()):
        raise ValueError('Stored notice acquisition identity differs')
    return receipt


def _identity(work, receipt, policy):
    checkpoint = work / receipt['checkpoint_file']
    if (checkpoint.parent != work or not checkpoint.resolve().is_relative_to(work.resolve())
            or not 0 < checkpoint.stat().st_size <= range_handoff.MAX_CHECKPOINT_LINE):
        raise ValueError('Bounded daily checkpoint required')
    with checkpoint.open('rb') as stream:
        checkpoint_sha256 = file_digest(stream, 'sha256').hexdigest()
    return {'version': VERSION, 'run_id': receipt['run_id'], 'checkpoint_sha256': checkpoint_sha256,
            'policy_sha256': digest(canonical(policy))}


def _acquire(work, parent, identity, acquisition):
    parent = work / parent
    final = parent / digest(canonical(identity))
    if final.is_dir():
        return _read_receipt(final, identity)

    parent.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(prefix='.acquire-', dir=parent) as temporary:
        staged = Path(temporary) / 'results'
        summary = acquisition(staged)
        result = {**summary, **identity, 'artifact_dir': str(final.relative_to(work))}
        (staged / 'receipt.json').write_bytes(canonical(result))
        # Another lease may finish after reclaim. Keep the first complete artifact directory.
        try:
            staged.rename(final)
        except OSError as error:
            if error.errno not in (EEXIST, ENOTEMPTY):
                raise
            return _read_receipt(final, identity)
    return result


def advance(work, receipt, policy, *, fetcher=None):
    """Acquire approved notice links once per exact daily export and policy version."""
    identity = {**_identity(work, receipt, policy), 'version': NOTICE_VERSION}

    def acquisition(staged):
        summary = range_handoff.run(work, policy, staged, checkpoint=receipt['checkpoint_file'],
                                    expected_run_id=receipt['run_id'], seconds=BUDGET_SECONDS, fetcher=fetcher)
        if summary['no_scoped_notice']:
            summary['status'] = 'no_scoped_notice'
        return summary

    return _acquire(work, 'notice-handoffs', identity, acquisition)


def advance_federal_directories(work, receipt, configuration, window, *, fetcher=None, connection=None):
    """Acquire evidence independently from reviewed Federal institution roots."""
    window = tuple(stamp.isoformat() for stamp in window)
    identity = {**_identity(work, receipt, configuration), 'version': DIRECTORY_VERSION,
                'root_id': receipt['root_id'], 'window': list(window)}

    def acquisition(staged):
        _verify_federal_export(work / receipt['checkpoint_file'], receipt, window)
        return run_directories(configuration, staged, window, fetcher=fetcher, seconds=BUDGET_SECONDS)

    result = _acquire(work, 'institution-handoffs', identity, acquisition)
    if connection is None:
        return result
    from rebuild.catalog.daily_notice_delivery import deliver_handoff

    # Re-enter signed intake on replay so a crash after acquisition cannot strand a notice.
    artifact = (work / result['artifact_dir']).resolve()
    if not artifact.is_relative_to((work / 'institution-handoffs').resolve()):
        raise ValueError('Federal directory handoff lies outside its evidence directory')
    delivery = deliver_handoff(connection, artifact, configuration['policy'], fetcher=fetcher)
    return {**result, 'signed_delivery': delivery}


def _verify_federal_export(checkpoint, receipt, window):
    days = set()
    with checkpoint.open('rb') as stream:
        for line in stream:
            entry, dates = range_handoff._checkpoint(line)
            payload = entry['result']
            day = payload['day']
            if (entry['run_id'] != receipt['run_id'] or dates != window or day in days
                    or payload['root']['id'] != receipt['root_id'] or payload['adapter'] != 'dou'):
                raise ValueError('Federal directory export does not match the settled gazette schedule')
            days.add(day)
    if len(days) != (date.fromisoformat(window[1]) - date.fromisoformat(window[0])).days + 1:
        raise ValueError('Federal directory export is missing gazette checkpoint days')
