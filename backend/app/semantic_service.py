"""Serve local multilingual embeddings on CPU; never return stored document text."""
import hashlib
import json
import os
from pathlib import Path
from threading import Lock
from functools import lru_cache

from fastapi import FastAPI
from pydantic import BaseModel, Field

from .postgres import open_repository

app = FastAPI()
_inference = Lock()
MODEL_REVISION = 'intfloat/multilingual-e5-small:614241f622f53c4eeff9890bdc4f31cfecc418b3'


@lru_cache(maxsize=1)
def _runtime():
    import torch
    from transformers import AutoModel, AutoTokenizer
    torch.set_num_threads(1)
    path = os.environ['DENTRO_EMBEDDING_PATH']
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
    model = AutoModel.from_pretrained(path, local_files_only=True).eval().to('cpu')
    return torch, tokenizer, model


def _encode(texts, prefix):
    with _inference:
        torch, tokenizer, model = _runtime()
        batch = tokenizer([prefix + text for text in texts], max_length=512, padding=True,
                          truncation=True, return_tensors='pt')
        with torch.inference_mode():
            output = model(**batch).last_hidden_state
            mask = batch['attention_mask']
            pooled = output.masked_fill(~mask[..., None].bool(), 0).sum(dim=1) / mask.sum(dim=1)[..., None]
            return torch.nn.functional.normalize(pooled, p=2, dim=1).tolist()


@lru_cache(maxsize=1)
def _repository():
    return open_repository(Path(os.environ.get('DENTRO_DATA_DIR', './data')), os.environ['DATABASE_URL'])


class IndexRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=16)


class ScoreRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    hashes: list[str] = Field(max_length=20000)


@app.post('/index')
def index(body: IndexRequest):
    """Persist vectors identified by content hash and pinned model revision."""
    from fastapi import HTTPException
    if any(not text.strip() or len(text) > 2500 for text in body.texts):
        raise HTTPException(422, 'Invalid passage size')
    texts = {hashlib.sha256(text.encode()).hexdigest(): text for text in body.texts}
    repo = _repository()
    with repo.connection() as db:
        known = {row['text_sha256'] for row in db.execute('SELECT text_sha256 FROM passage_embeddings WHERE model=? AND text_sha256 IN (' +
            ','.join('?' for _ in texts) + ')', (MODEL_REVISION, *texts))}
    pending = [(digest, text) for digest, text in texts.items() if digest not in known]
    if pending:
        vectors = _encode([text for _, text in pending], 'passage: ')
        with repo.connection() as db:
            db.executemany('''INSERT INTO passage_embeddings(model,text_sha256,vector) VALUES (?,?,?)
                ON CONFLICT(model,text_sha256) DO NOTHING''',
                [(MODEL_REVISION, digest, json.dumps(vector)) for (digest, _), vector in zip(pending, vectors)])
    return {'indexed': len(texts)}


@app.post('/score')
def score(body: ScoreRequest):
    """Return similarities only for requested passage hashes, never corpus-wide results."""
    from fastapi import HTTPException
    if any(len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest) for digest in body.hashes):
        raise HTTPException(422, 'Invalid passage hash')
    vectors = {}
    with _repository().connection() as db:
        for start in range(0, len(body.hashes), 500):
            batch = body.hashes[start:start + 500]
            for row in db.execute('SELECT text_sha256,vector FROM passage_embeddings WHERE model=? AND text_sha256 IN (' +
                    ','.join('?' for _ in batch) + ')', (MODEL_REVISION, *batch)):
                vectors[row['text_sha256']] = json.loads(row['vector'])
    if not vectors:
        return {'scores': {}}
    query = _encode([body.question], 'query: ')[0]
    return {'scores': {digest: sum(left * right for left, right in zip(query, vector))
                       for digest, vector in vectors.items()}}


@app.get('/health')
def health():
    """Report service readiness without loading models or using a GPU."""
    return {'status': 'ok', 'device': 'cpu', 'model': MODEL_REVISION}
