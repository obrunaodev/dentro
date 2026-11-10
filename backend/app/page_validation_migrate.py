"""Run one bounded legacy-validation migration batch; default to inspection only."""
import argparse
import json
import os
from pathlib import Path

from .postgres import open_repository
from .page_validation_migration import migrate_legacy_pages, migrate_validation_jobs
from .page_validation_policy import runtime_policy_fields
from .page_validation_store import retain_policy


def main():
    """Expose explicit dry-run and application without an unbounded background loop."""
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scope',choices=('pages','jobs'))
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--after-job',default='')
    parser.add_argument('--limit',type=int,default=32)
    args=parser.parse_args()
    if not 1<=args.limit<=128:
        parser.error('--limit must be between 1 and 128')
    repo=open_repository(Path(os.environ.get('DATA_DIR','data')),os.environ.get('DATABASE_URL'))
    if args.scope=='pages':
        result=migrate_legacy_pages(repo,args.limit,args.apply)
    else:
        from .ingestion_storage import identity
        fields=runtime_policy_fields()
        policy=identity({'domain':'dentro.page-policy.v1','validator_revision':fields[0],
                         'options_sha256':fields[1],'dependency_contract_revision':fields[2]})
        if args.apply:
            with repo.connection() as db:
                retain_policy(db,*fields)
        result=migrate_validation_jobs(repo,policy,args.limit,args.apply,args.after_job)
    print(json.dumps(result,sort_keys=True))


if __name__=='__main__':
    main()
