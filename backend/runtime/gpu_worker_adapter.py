"""Wrap explicitly configured worker functions in the shared GPU admission protocol."""
import argparse
import functools
import importlib
import os
import sys

from .gpu_lock import gpu_lease
from .inference_gateway import release_models


def guarded(function):
    """Reserve GPU admission for a worker call without changing its business behavior."""
    @functools.wraps(function)
    def execute(*args, **kwargs):
        with gpu_lease(os.environ['DENTRO_GPU_LOCK_DIR'], timeout=3600):
            release_models()
            try:
                return function(*args, **kwargs)
            finally:
                torch = sys.modules.get('torch')
                if torch is not None and torch.cuda.is_initialized():
                    for device in range(torch.cuda.device_count()):
                        torch.cuda.synchronize(device)
                        with torch.cuda.device(device):
                            torch.cuda.empty_cache()
    return execute


def main():
    """Run an existing worker with admission at its inspected initialization and job boundaries."""
    if os.environ.get('OTEL_EXPORTER_OTLP_ENDPOINT') and not os.environ.get('DENTRO_INSTRUMENTED_WORKER'):
        # Preserve the existing worker's optional telemetry when replacing its startup command.
        os.environ['DENTRO_INSTRUMENTED_WORKER'] = '1'
        os.environ['OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED'] = 'true'
        os.execvp('opentelemetry-instrument', ['opentelemetry-instrument', sys.executable,
                  '-m', 'runtime.gpu_worker_adapter', *sys.argv[1:]])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--module', required=True)
    parser.add_argument('--entry', required=True)
    parser.add_argument('--guard', action='append', required=True)
    arguments = parser.parse_args()
    module = importlib.import_module(arguments.module)
    for name in arguments.guard:
        function = getattr(module, name)
        if not callable(function):
            raise ValueError('Configured GPU boundary is not callable')
        setattr(module, name, guarded(function))
    getattr(module, arguments.entry)()


if __name__ == '__main__':
    main()
