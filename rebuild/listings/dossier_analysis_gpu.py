"""Run one post-extraction Qwen request under iaia's shared GPU admission."""

import json
import os
import subprocess
import sys
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep
from urllib.request import urlopen

from backend.runtime.gpu_lock import gpu_lease
from rebuild.listings.dossier_analysis import review

_LIB = '/opt/ollama/lib/ollama'
_MODEL = '/weights/Qwen3.6-35B-A3B-Q4_K_M.gguf'


def _gpu():
    line = subprocess.check_output(['nvidia-smi', '--query-gpu=memory.free,temperature.gpu',
                                    '--format=csv,noheader,nounits'], text=True, timeout=3)
    return tuple(int(value.strip()) for value in line.split(','))


def _ready(process):
    deadline = monotonic() + 120
    while monotonic() < deadline and process.poll() is None:
        try:
            with urlopen('http://127.0.0.1:11434/health', timeout=2):
                return
        except OSError:
            sleep(.5)
    raise RuntimeError('Private Qwen process did not become ready')


def _monitor(process, stop, held):
    while not stop.wait(.5) and process.poll() is None:
        try:
            free, temperature = _gpu()
        except (OSError, ValueError, subprocess.SubprocessError):
            free, temperature = 0, 82
        if free < 2048 or temperature >= 82:
            held.set()
            process.terminate()
            return


def _infer(request):
    free, temperature = _gpu()
    if free < 14336 or temperature >= 78:
        raise RuntimeError('GPU admission held for available memory or temperature')
    env = dict(os.environ, LD_LIBRARY_PATH=f'{_LIB}:{_LIB}/cuda_v12',
               GGML_BACKEND_PATH=f'{_LIB}/cuda_v12/libggml-cuda.so')
    command = [f'{_LIB}/llama-server', '-m', _MODEL, '--host', '127.0.0.1', '--port', '11434',
               '--ctx-size', '3072', '--parallel', '1', '--n-gpu-layers', '20', '--threads', '6',
               '--threads-batch', '6', '--device', 'CUDA0', '--fit', 'off', '--reasoning-budget', '0']
    with subprocess.Popen(command, env=env, stdout=sys.stderr) as process:
        stop, held = Event(), Event()
        guard = Thread(target=_monitor, args=(process, stop, held), daemon=True)
        guard.start()
        try:
            _ready(process)
            if request.get('task') == 'source_recheck':
                from rebuild.listings.source_recheck_advice import advise

                result = advise(request['reference_url'],request['html'].encode(),request['kind'])
            else:
                result = review(request['evidence'], request['question'])
            if held.is_set():
                raise RuntimeError('GPU headroom changed during analysis')
            return result
        finally:
            stop.set()
            guard.join(timeout=4)
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()


def main():
    """Read one exported passage on stdin and release GPU memory after analysis."""
    request = json.loads(sys.stdin.buffer.read(20 * 1024 * 1024))
    if not Path(_MODEL).is_file():
        raise ValueError('Pinned Qwen weights were not mounted')
    with gpu_lease('/gpu-admission', timeout=120, device=1):
        finding = _infer(request)
    print(json.dumps(finding, ensure_ascii=False))


if __name__ == '__main__':
    main()
