"""Run a bounded, deterministic CUDA comparison inside an existing image exposing one GPU."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess


def compare_results(baseline, current):
    """Compare only matching hardware/software runs and retain numerical output differences."""
    if not isinstance(baseline, dict) or not isinstance(current, dict):
        raise ValueError('Benchmark reports must be objects')
    for key in ('gpu_uuid', 'pci_bus_id', 'torch_version', 'cuda_version', 'driver_version'):
        if baseline[key] != current[key]:
            raise ValueError('Benchmark environment changed: ' + key)
    previous = {item['name']: item['median_ms'] for item in baseline['measurements']}
    if set(previous) != {item['name'] for item in current['measurements']}:
        raise ValueError('Benchmark workloads differ')
    for sample in current['telemetry']:
        for key in ('power_limit_w', 'graphics_mhz', 'memory_mhz'):
            if sample[key] != baseline['telemetry'][0][key]:
                raise ValueError('Observed GPU settings changed: ' + key)
    return {'bit_identical': baseline['numerical_hashes'] == current['numerical_hashes'],
            'speedups': [{'name': item['name'], 'baseline_ms': previous[item['name']],
                          'current_ms': item['median_ms'], 'throughput_ratio': previous[item['name']] / item['median_ms']}
                         for item in current['measurements']]}


def _telemetry():
    rows = subprocess.check_output(['nvidia-smi', '--query-gpu=uuid,pci.bus_id,temperature.gpu,power.limit,clocks.current.graphics,clocks.current.memory,driver_version',
                                    '--format=csv,noheader,nounits'], text=True).strip().splitlines()
    if len(rows) != 1:
        raise RuntimeError('Benchmark container must expose exactly one GPU')
    uuid, bus, temperature, power, graphics, memory, driver = [part.strip() for part in rows[0].split(',')]
    domain, device, function = bus.split(':')
    if int(temperature) >= 75:
        raise RuntimeError('GPU temperature reached the conservative 75 C test limit')
    return {'gpu_uuid': uuid, 'pci_bus_id': f'{int(domain, 16):04x}:{device}:{function}',
            'temperature_c': int(temperature), 'power_limit_w': float(power),
            'graphics_mhz': int(graphics), 'memory_mhz': int(memory), 'driver_version': driver}


def _correctness(torch):
    hashes = {}
    for name, dtype in (('fp16', torch.float16), ('bf16', torch.bfloat16), ('tf32', torch.float32)):
        torch.backends.cuda.matmul.allow_tf32 = name == 'tf32'
        generator = torch.Generator(device='cpu').manual_seed(12345)
        a = (torch.randn(256, 256, generator=generator) / 16).to(dtype)
        b = (torch.randn(256, 256, generator=generator) / 16).to(dtype)
        reference = a.double() @ b.double()
        result = (a.cuda() @ b.cuda()).cpu()
        relative = torch.linalg.vector_norm(result.double() - reference) / torch.linalg.vector_norm(reference)
        if not torch.isfinite(result).all() or relative.item() >= .01:
            raise RuntimeError('Numerical validation failed: ' + name)
        hashes[name] = hashlib.sha256(result.contiguous().view(torch.uint8).numpy().tobytes()).hexdigest()
    return hashes


def _measure(torch, operation):
    for _ in range(3):
        operation()
    torch.cuda.synchronize()
    samples = []
    for _ in range(10):
        start, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
        start.record()
        result = operation()
        end.record()
        end.synchronize()
        samples.append(start.elapsed_time(end))
    if not torch.isfinite(result).all():
        raise RuntimeError('Benchmark produced non-finite output')
    return statistics.median(samples)


def run_benchmark(expected_uuid):
    """Measure FP32-accumulation matrix paths and BF16 attention without loading any AI model."""
    if not isinstance(expected_uuid, str) or not expected_uuid.startswith('GPU-'):
        raise ValueError('A saved GPU UUID is required')
    os.environ['CUBLAS_WORKSPACE_CONFIG'] = ':4096:8'
    import torch
    before = _telemetry()
    if before['gpu_uuid'] != expected_uuid or torch.cuda.device_count() != 1:
        raise RuntimeError('The intended single GPU was not isolated')
    torch.use_deterministic_algorithms(True)
    torch.set_num_threads(2)
    torch.backends.cuda.matmul.allow_fp16_reduced_precision_reduction = False
    torch.backends.cuda.matmul.allow_bf16_reduced_precision_reduction = False
    hashes = _correctness(torch)
    measurements, telemetry = [], [before]
    for name, dtype in (('fp16', torch.float16), ('bf16', torch.bfloat16), ('tf32', torch.float32)):
        torch.backends.cuda.matmul.allow_tf32 = name == 'tf32'
        for size in (4096, 8192):
            torch.manual_seed(12345)
            a, b = [torch.randn(size, size, dtype=dtype, device='cuda') for _ in range(2)]
            elapsed = _measure(torch, lambda: a @ b)
            measurements.append({'name': f'{name}-{size}', 'median_ms': elapsed, 'tflops': 2 * size ** 3 / (elapsed * 1e9)})
            telemetry.append(_telemetry())
            del a, b
    q, k, v = [torch.randn(1, 16, 1024, 64, dtype=torch.bfloat16, device='cuda') for _ in range(3)]
    elapsed = _measure(torch, lambda: torch.nn.functional.scaled_dot_product_attention(q, k, v))
    measurements.append({'name': 'bf16-attention-1024', 'median_ms': elapsed})
    telemetry.append(_telemetry())
    return {'created_at': datetime.now(timezone.utc).isoformat(), 'correctness_passed': True,
            'gpu_uuid': before['gpu_uuid'], 'pci_bus_id': before['pci_bus_id'],
            'torch_version': str(torch.__version__), 'cuda_version': torch.version.cuda, 'driver_version': before['driver_version'],
            'numerical_hashes': hashes, 'measurements': measurements, 'telemetry': telemetry}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-uuid', required=True)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--baseline', type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Refusing to overwrite an existing benchmark')
    report = run_benchmark(args.expected_uuid)
    if args.baseline:
        report['comparison'] = compare_results(json.loads(args.baseline.read_text()), report)
        report['correctness_passed'] = report['comparison']['bit_identical']
    args.output.write_text(json.dumps(report, indent=2))
    args.output.chmod(0o600)
    print(json.dumps(report))
    if not report['correctness_passed']:
        raise SystemExit('Output differs from the stock baseline; do not approve this unlock')


if __name__ == '__main__':
    main()
