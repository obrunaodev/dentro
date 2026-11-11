"""Compare real selected/consultable text with an original-PDF oracle, not parser output."""
import json
from pathlib import Path
from app.ingestion_acts import advance_acts
from app.page_validation_store import resolve_page_set
from app.page_validation_readers import resolved_page
from app.ingestion_workspace_text import owned_text_batch
from collectors.banks import normalized


def verify_original_ownership(replay):
    oracle=json.loads((Path(__file__).parent/'fixtures/ownership-original-oracle.json').read_text())
    digest=replay.edition['document']['sha256']
    assert digest==oracle['document_sha256']
    with replay.repo.connection() as db:
        decisions={}
        for first in range(1,70,16):
            decisions.update(resolve_page_set(db,digest,replay.policy,list(range(first,min(first+16,70)))))
        associations=[dict(row) for row in db.execute('SELECT * FROM contest_resources WHERE resource_key=?',(replay.index['resource_key'],))]
        facts=db.execute('''SELECT COUNT(*) FROM ingestion_page_facts fact JOIN contest_resources association
            ON association.id=fact.association_id AND association.desired_generation=fact.generation
            WHERE association.resource_key=?''',(replay.index['resource_key'],)).fetchone()[0]
    assert facts==oracle['owned_fact_pages'],facts
    assert len(associations)==2
    assert len({row['workspace_id'] for row in associations})==1
    for row in associations:
        unit=json.loads(row['desired_input'])['context']['unit_locator']
        kind='opening' if unit['unit_key']==replay.parent['unit_key'] else 'annex'
        expected=oracle[kind]
        assert (unit['start']['page'],unit['end']['page'])==(expected['first_page'],expected['last_page'])
        pages=[];after=0
        for _ in range(9):
            batch=owned_text_batch(replay.repo,row['workspace_id'],row['id'],after=after)
            pages+=batch['pages']
            if batch['next_after'] is None:break
            after=batch['next_after']
        else:raise AssertionError('Owned page oracle exceeded bounded read budget')
        assert [p['page'] for p in pages]==list(range(expected['first_page'],expected['last_page']+1))
        if kind=='opening':
            for endpoint,field in ((0,'excluded_first_page'),(-1,'excluded_last_page')):
                source=decisions[pages[endpoint]['page']]['candidate']['text']
                for forbidden in expected[field]:
                    needle=' '.join(normalized(forbidden).split())
                    assert needle in ' '.join(normalized(source).split()),'Missing independent exclusion witness'
                    assert needle not in ' '.join(normalized(pages[endpoint]['text']).split()),'Neighbour publication leaked'
    verify_original_batches(replay,oracle,decisions)
    replay.step('original_ownership_oracle_passed',facts=facts,units=2,opening=[22,62],annex=[67,69])


def verify_original_batches(replay,oracle,decisions):
    pages=[resolved_page(d) if d['state']=='accepted' else {'page':n,'text':'','validation':{'accepted':False}}
           for n,d in sorted(decisions.items())]
    schedules=[[1]*69,[8]*8+[5],[69],[21,1,39,1,1,3,1,1,1]]
    for schedule in schedules:
        cursor={};acts=[];offset=0
        for count in schedule:
            result=advance_acts(cursor,pages[offset:offset+count],replay.edition['definition']['config']['act_boundary'],offset+count==69)
            offset+=count;cursor=result['cursor'];acts+=result['acts']
        opening=next(a for a in acts if a.get('native_id')==replay.parent['native_id'] and not a.get('is_annex'))
        annex=next(a for a in acts if a.get('is_annex') and a['start']['page']==oracle['annex']['first_page'])
        for act,kind in ((opening,'opening'),(annex,'annex')):
            assert (act['start']['page'],act['end']['page'])==(oracle[kind]['first_page'],oracle[kind]['last_page'])
        assert opening['boundary_confirmed']
