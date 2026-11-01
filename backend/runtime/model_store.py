"""Seed private runtime metadata without modifying the host model manifests or weight files."""
import os
import shutil
from pathlib import Path


def initialize_model_metadata(source, destination):
    """Copy legacy manifests once so the isolated Ollama runtime can migrate its own metadata."""
    if not isinstance(source, str) or not isinstance(destination, str):
        raise ValueError('Invalid model metadata paths')
    origin, target = Path(source), Path(destination)
    if not origin.is_dir():
        raise ValueError('Source model manifests are unavailable')
    target.mkdir(parents=True, exist_ok=True)
    if not (target / 'manifests').exists() and not (target / 'manifests-v2').exists():
        shutil.copytree(origin, target / 'manifests')


if __name__ == '__main__':
    initialize_model_metadata(os.environ['DENTRO_MODEL_MANIFESTS'], os.environ['DENTRO_MODEL_METADATA'])
