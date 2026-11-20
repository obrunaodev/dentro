"""Keep a bounded acquisition receipt for a settled daily gazette export."""
from errno import EEXIST, ENOTEMPTY
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

from rebuild.blind.handoff_trust import validate_policy
from rebuild.events.transport import fetch
from rebuild.institutions.source import canonical, decode, digest
from rebuild.listings import range_handoff


VERSION = 1
BUDGET_SECONDS = 45


def load_policy(path):
    """Read the reviewed acquisition policy installed by the service operator."""
    with path.open('rb') as stream:
        raw = stream.read(256 * 1024 + 1)
    if not 0 < len(raw) <= 256 * 1024:
        raise ValueError('Bounded handoff policy required')
    policy = decode(raw)
    validate_policy(policy)
    return policy


def _read_receipt(final, identity):
    receipt = decode((final / 'receipt.json').read_bytes())
    if not isinstance(receipt, dict) or any(receipt.get(key) != value for key, value in identity.items()):
        raise ValueError('Stored notice acquisition identity differs')
    return receipt


def advance(work, receipt, policy, *, fetcher=fetch):
    """Acquire approved notice links once per exact daily export and policy version."""
    checkpoint = work / receipt['checkpoint_file']
    if (checkpoint.parent != work or not checkpoint.resolve().is_relative_to(work.resolve())
            or not 0 < checkpoint.stat().st_size <= range_handoff.MAX_CHECKPOINT_LINE):
        raise ValueError('Bounded daily checkpoint required')
    with checkpoint.open('rb') as stream:
        checkpoint_sha256 = file_digest(stream, 'sha256').hexdigest()
    identity = {'version': VERSION, 'run_id': receipt['run_id'], 'checkpoint_sha256': checkpoint_sha256,
                'policy_sha256': digest(canonical(policy))}
    parent = work / 'notice-handoffs'
    final = parent / digest(canonical(identity))
    if final.is_dir():
        return _read_receipt(final, identity)

    parent.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(prefix='.acquire-', dir=parent) as temporary:
        staged = Path(temporary) / 'results'
        summary = range_handoff.run(work, policy, staged, checkpoint=checkpoint.name,
                                    expected_run_id=receipt['run_id'], seconds=BUDGET_SECONDS, fetcher=fetcher)
        if summary['no_scoped_notice']:
            summary['status'] = 'no_scoped_notice'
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
