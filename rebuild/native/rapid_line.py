"""Observe an exact line with the packaged, pinned PP-OCRv6 CPU recognizer."""
from hashlib import sha256
from importlib.metadata import distribution, version
import io
import json
from math import ceil, isfinite
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from unicodedata import normalize

from PIL import Image, ImageOps

_MODEL = 'rapidocr/models/PP-OCRv6_rec_small.onnx'
_MODEL_BYTES = 21_234_383
_MODEL_SHA256 = '6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884'
_VERSIONS = {'rapidocr': '3.10.0', 'opencv-python-headless': '5.0.0.93', 'numpy': '2.5.4', 'pillow': '13.0.0'}
_BOUND_BYTES = 512 * 1024
_PROFILES = ((1, 0), (2, 0), (1, 2))


def observe_line(source, deadline):
    """Return a subprocess-bound independent OCR observation for one source crop."""
    from rebuild.native.adapter import _run

    if not isinstance(source, Image.Image) or not isfinite(deadline):
        raise ValueError('Exact line pixels and a finite OCR deadline are required')
    with TemporaryDirectory(prefix='dentro-line-ocr-') as directory:
        path = Path(directory) / 'source.png'
        source.save(path, format='PNG')
        source_sha256 = sha256(path.read_bytes()).hexdigest()
        raw, _ = _run([sys.executable, __file__, str(path)], min(deadline, time.monotonic() + 12),
                      _BOUND_BYTES, serial_omp=True)
    result = json.loads(raw)
    if (not isinstance(result, dict) or result.get('model_sha256') != _MODEL_SHA256
            or result.get('versions') != _VERSIONS or result.get('engine') != 'opencv-dnn-cpu'
            or result.get('source_sha256') != source_sha256):
        raise ValueError('Unpinned independent OCR observation')
    return result


def _varint(data, offset):
    value = 0
    for shift in range(0, 70, 7):
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
    raise ValueError('Invalid pinned OCR model metadata')


def _fields(data):
    # The digest is checked before reading ModelProto.metadata_props (field 14).
    offset = 0
    while offset < len(data):
        key, offset = _varint(data, offset)
        wire_type = key & 7
        if wire_type == 0:
            _, offset = _varint(data, offset)
        elif wire_type == 2:
            size, offset = _varint(data, offset)
            yield key >> 3, data[offset:offset + size]
            offset += size
        elif wire_type in (1, 5):
            offset += 8 if wire_type == 1 else 4
        else:
            raise ValueError('Invalid pinned OCR model field')


def _pinned_model():
    if {name: version(name) for name in _VERSIONS} != _VERSIONS:
        raise ValueError('Independent OCR runtime versions differ from qualification')
    path = distribution('rapidocr').locate_file(_MODEL)
    with path.open('rb') as model:
        payload = model.read(_MODEL_BYTES + 1)
    if len(payload) != _MODEL_BYTES or sha256(payload).hexdigest() != _MODEL_SHA256:
        raise ValueError('Independent OCR model differs from qualification')
    for key, prop in _fields(memoryview(payload)):
        if key != 14:
            continue
        entry = dict(_fields(prop))
        if entry.get(1) == b'character':
            labels = ['', *entry[2].tobytes().decode('utf-8').splitlines(), ' ']
            if len(labels) == 18_710:
                return payload, labels
    raise ValueError('Pinned OCR model vocabulary is missing')


def _prepare(image, cv2, np):
    width = ceil(48 * image.width / image.height)
    if not 1 <= width <= 2048:
        raise ValueError('Independent OCR input exceeds the model width')
    bgr = np.asarray(image.convert('RGB'))[:, :, ::-1]
    channels = cv2.resize(bgr, (width, 48)).transpose(2, 0, 1).astype(np.float32) / 127.5 - 1
    tensor = np.zeros((1, 3, 48, max(width, 320)), dtype=np.float32)
    tensor[0, :, :, :width] = channels
    return tensor


def _decode(output, labels, np):
    if (output.ndim != 3 or output.shape[0] != 1 or not 1 <= output.shape[1] <= 512
            or output.shape[2] != len(labels)):
        raise ValueError('Independent OCR output shape differs from the model')
    result = output[0]
    indices = result.argmax(axis=1)
    selected = [(labels[j], float(result[i, j])) for i, j in enumerate(indices)
                if j and (i == 0 or j != indices[i - 1])]
    if (not selected or any(len(char) != 1 or not char.isprintable() or not 0 <= score <= 1
                            for char, score in selected)):
        raise ValueError('Independent OCR glyphs are invalid')
    literal = ''.join(char for char, _ in selected)
    if normalize('NFC', literal) != literal:
        raise ValueError('Independent OCR glyph alignment is ambiguous')
    return literal, [round(score, 6) for _, score in selected]


def _read(path):
    import cv2
    import numpy as np

    payload, labels = _pinned_model()
    cv2.setNumThreads(1)
    cv2.ocl.setUseOpenCL(False)
    net = cv2.dnn.readNetFromONNX(np.frombuffer(payload, dtype=np.uint8))
    net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
    net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
    with path.open('rb') as stream:
        source_png = stream.read(_BOUND_BYTES + 1)
    if not 0 < len(source_png) <= _BOUND_BYTES:
        raise ValueError('Independent OCR source is outside bounds')
    with Image.open(io.BytesIO(source_png)) as opened:
        if opened.format != 'PNG' or not 1 <= opened.width <= 720 or not 8 <= opened.height <= 360:
            raise ValueError('Independent OCR source geometry is outside bounds')
        source = opened.convert('RGB')
    observations = []
    for zoom, padding in _PROFILES:
        image = source if zoom == 1 else source.resize((source.width * zoom, source.height * zoom),
                                                       Image.Resampling.BICUBIC)
        image = ImageOps.expand(image, border=padding, fill='white')
        tensor = _prepare(image, cv2, np)
        net.setInput(tensor)
        literal, scores = _decode(net.forward(), labels, np)
        observations.append({'scale': zoom, 'padding_pixels': padding, 'literal': literal, 'glyph_scores': scores,
                             'input_sha256': sha256(tensor.tobytes()).hexdigest()})
    return {'engine': 'opencv-dnn-cpu', 'model_sha256': _MODEL_SHA256, 'versions': _VERSIONS,
            'source_sha256': sha256(source_png).hexdigest(), 'observations': observations}


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('One exact line PNG is required')
    print(json.dumps(_read(Path(sys.argv[1])), ensure_ascii=False, allow_nan=False))
