"""Prepare extraction and multilingual search models before CPU services start."""
import os
from pathlib import Path


def main():
    """Download only the layout, table, and pinned retrieval models used by the document services."""
    from docling.utils.model_downloader import download_models
    from huggingface_hub import snapshot_download
    root = Path(os.environ.get('DOCLING_ARTIFACTS_PATH', '/models'))
    root.mkdir(parents=True, exist_ok=True)
    download_models(output_dir=root, with_code_formula=False, with_picture_classifier=False, with_rapidocr=False)
    snapshot_download('intfloat/multilingual-e5-small', revision='614241f622f53c4eeff9890bdc4f31cfecc418b3',
                      local_dir=root / 'retrieval', allow_patterns=['config.json', 'model.safetensors',
                          'tokenizer.json', 'tokenizer_config.json', 'special_tokens_map.json'])


if __name__ == '__main__':
    main()
