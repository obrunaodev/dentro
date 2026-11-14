"""Authenticate frozen M01 artifacts against their source before owner registration."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import time

from .ingestion_queue_manifest import create_manifest, capture_batch, assess_duplicates
from .ingestion_storage import encode, identifier, identity


def owner_only(repo):
    """Require maintenance ownership on PostgreSQL; SQLite uses its file owner's development trust boundary."""
    with repo.connection() as db:
        if hasattr(db,'raw') and not db.execute('''SELECT pg_has_role(current_user,c.relowner,'USAGE')
            OR (SELECT rolsuper FROM pg_roles WHERE rolname=current_user)
            FROM pg_class c WHERE c.oid='ingestion_registered_manifests'::regclass''').fetchone()[0]:
            raise PermissionError('Database-owner maintenance credentials required')


@contextmanager
def private_manifest(path):
    """Copy and hash one artifact into a private stable file before parsing any of its tables."""
    with tempfile.TemporaryDirectory(prefix='dentro-manifest-') as folder:
        target=Path(folder)/'manifest.sqlite'
        digest=hashlib.sha256()
        descriptor=os.open(path,os.O_RDONLY|os.O_NONBLOCK)
        with os.fdopen(descriptor,'rb') as source,target.open('xb') as output:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ValueError('Manifest must be a regular file')
            os.chmod(target,0o600)
            size=0
            while block:=source.read(1024*1024):
                size+=len(block)
                if size>256*1024*1024:raise ValueError('Manifest exceeds the maintenance artifact limit')
                output.write(block);digest.update(block)
        try:
            with closing(sqlite3.connect(target.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                db.row_factory=sqlite3.Row
                tables={row['name']:row['type'] for row in db.execute("SELECT name,type FROM sqlite_master WHERE name IN ('metadata','jobs','attachments','duplicates')")}
                if tables!={name:'table' for name in ('metadata','jobs','attachments','duplicates')}:
                    raise ValueError('Manifest requires ordinary M01 tables')
                yield target,digest.hexdigest(),db
        except sqlite3.Error as error:
            raise ValueError('Invalid or corrupted manifest') from error


def _metadata(db,snapshot):
    try:
        rows=db.execute('SELECT * FROM metadata').fetchall()
        if len(rows)!=1:raise ValueError('Exactly one manifest header is required')
        meta=dict(rows[0])
        if (meta['snapshot_id']!=snapshot or meta['complete']!=1 or meta['duplicates_complete']!=1
                or not isinstance(meta['source_snapshot'],str) or not meta['source_snapshot']
                or not isinstance(meta['upper_id'],str) or type(meta['as_of']) is not int):
            raise ValueError('Matching complete frozen manifest required')
        return meta
    except (sqlite3.Error,KeyError) as error:
        raise ValueError('Invalid M01 manifest') from error


def _contents(db):
    digest=hashlib.sha256()
    schema=[dict(row) for row in db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name")]
    digest.update(json.dumps(schema,sort_keys=True).encode())
    for table,order in (('metadata','snapshot_id'),('jobs','id'),('attachments','id'),('duplicates','id')):
        digest.update(table.encode())
        cursor=db.execute('SELECT * FROM '+table+' ORDER BY '+order)
        while rows:=cursor.fetchmany(100):
            for row in rows:digest.update((json.dumps(dict(row),sort_keys=True,ensure_ascii=False)+'\n').encode())
    return digest.hexdigest()


def _verify_source(frozen,path,meta,deadline):
    # Rebuild using the trusted producer; file-provided decisions and duplicate relations are not authority.
    with tempfile.TemporaryDirectory(prefix='dentro-m01-verify-') as folder:
        expected=Path(folder)/'expected.sqlite'
        create_manifest(frozen,expected,meta['snapshot_id'],meta['as_of'])
        for operation in (capture_batch,assess_duplicates):
            while True:
                if time.monotonic()>deadline:raise ValueError('Manifest verification exceeded its bounded maintenance turn')
                result=(operation(frozen,expected,meta['snapshot_id']) if operation is capture_batch else operation(expected,meta['snapshot_id']))
                if result['complete']:break
        with closing(sqlite3.connect(expected)) as rebuilt,closing(sqlite3.connect(path)) as supplied:
            rebuilt.row_factory=supplied.row_factory=sqlite3.Row
            if _contents(rebuilt)!=_contents(supplied):
                raise ValueError('Manifest does not match the trusted frozen source')


def _retain_artifact(copy,root,digest):
    root=Path(root);root.mkdir(mode=0o700,parents=True,exist_ok=True)
    target=root/(digest+'.sqlite')
    # Publish only complete bytes; a crash while copying must not poison an idempotent retry.
    with tempfile.TemporaryDirectory(prefix='.manifest-',dir=root) as folder:
        staged=Path(folder)/'artifact.sqlite'
        with copy.open('rb') as source,staged.open('xb') as output:
            os.chmod(staged,0o600)
            while block:=source.read(1024*1024):output.write(block)
            output.flush();os.fsync(output.fileno())
        os.chmod(staged,0o400)
        try:
            os.link(staged,target)
        except FileExistsError:
            with private_manifest(target) as (_,stored,_db):
                if stored!=digest:raise ValueError('Artifact storage identity conflict')
    return target


def register_manifest(repo,frozen,path,snapshot_id,candidates,artifact_root):
    """Register an owner-verified immutable manifest and explicit frozen retirement selection."""
    identifier(snapshot_id)
    if (not isinstance(candidates,(list,tuple)) or not 1<=len(candidates)<=1000
            or any(not isinstance(value,str) or not value for value in candidates)
            or len(set(candidates))!=len(candidates)):
        raise ValueError('An explicit distinct bounded candidate selection is required')
    for candidate in candidates:identifier(candidate)
    owner_only(repo)
    with private_manifest(path) as (copy,digest,db):
        meta=_metadata(db,snapshot_id)
        selected=sorted(candidates)
        for candidate in selected:
            if db.execute('SELECT 1 FROM jobs WHERE id=?',(candidate,)).fetchone() is None:
                raise ValueError('Candidate absent from frozen manifest')
            pair=db.execute('SELECT retained_id FROM duplicates WHERE id=?',(candidate,)).fetchone()
            if pair is not None and pair[0] in selected:
                raise ValueError('Representative cannot also be selected for retirement')
        key=identity({'version':1,'digest':digest,'snapshot':snapshot_id,'candidates':selected})
        with repo.connection() as current:
            existing=current.execute('SELECT * FROM ingestion_registered_manifests WHERE id=?',(key,)).fetchone()
        if existing is not None:
            with private_manifest(existing['artifact_path']) as (_,saved,_db):
                if saved!=digest:raise ValueError('Registered artifact was tampered')
            return key
        _verify_source(frozen,copy,meta,time.monotonic()+60)
        target=_retain_artifact(copy,artifact_root,digest)
        with repo.connection() as current:
            current.execute('INSERT INTO ingestion_registered_manifests VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
                (key,1,digest,snapshot_id,meta['source_snapshot'],meta['upper_id'],str(target.resolve()),encode({'ids':selected}),int(time.time())))
        return key
