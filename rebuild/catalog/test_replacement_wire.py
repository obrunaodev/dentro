"""Reject malformed replacement packets without weakening the federal catalog codec."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from uuid import uuid4

from rebuild.catalog.official_catalog_wire import validate_envelope
from rebuild.catalog.replacement_wire import VERSION,validate_payload,validate_restoration
from rebuild.delivery.contract import ContractError, digest


def reviewed_payload(*, expired=False):
    """Build one distinct synthetic replacement evidence packet."""
    contest,opening,amendment,offering = (str(uuid4()) for _ in range(4))
    citation_pages = {'previous_row':2,'replacement_marker':4,'replacement_row':5,'seal':6}
    citations = {}
    for index,name in enumerate(('opening','annex','employer','organizer'),1):
        citations[name] = {'source_url':f'https://{name}.example.org/publicacao.pdf',
                           'document_digest':f'{index:064x}','origin_id':f'{index+10:064x}',
                           'receipt_binding':f'{index+20:064x}',
                           'pages':citation_pages.copy() if index>2 else {'row':1}}
    row = {'title':'Analista de Sistemas','workplace':'Cidade de teste','weekly_hours':30,
           'salary_brl_cents':430000,'vacancies':{'total':4,'open':3,'pcd':1,'ppp':0}}
    checked = datetime.now(timezone.utc)-timedelta(days=2 if expired else 0)
    review = {'proof_id':'e'*64,'contest_id':contest,'opening_act_id':opening,'amendment_act_id':amendment,
              'offering_id':offering,'issuer_name':'Órgão de teste','opening_number':'2/2026',
              'opening_signed_on':'2026-02-01','source_checked_at':checked.isoformat(),
              'authority_expires_at':(checked+timedelta(hours=12)).isoformat(),
              'amendment':{'ordinal':'terceira','signed_on':'2026-03-01','published_on':'2026-03-02',
                           'sei_document':'7778','process':'13.1/2026-1'},
              'offering':{'code':175,'regime':'CLT','previous':row,'replacement':deepcopy(row)},
              'citations':citations,'selection_eligible':False,'lifecycle':'verification_pending'}
    return {'variant':'reviewed_replacement','contest_id':contest,'revision':1,'replacement':review,
            'effective_scope':{'kind':'offering','act_id':opening,'offering_id':offering}}


def hold_payload(reference):
    """Bind a synthetic hold to the exact reviewed reference and scope."""
    return {'variant':'replacement_hold','contest_id':reference['contest_id'],
            'effective_scope':reference['effective_scope'],'revision':reference['revision']+1,
            'proof_id':reference['replacement']['proof_id'],'reference_revision':reference['revision'],
            'reference_payload_digest':digest(reference)}


class ReplacementWireTests(TestCase):
    def test_restoration_requires_both_rechecks_to_follow_the_old_pair(self):
        reference = reviewed_payload(expired=True)
        hold = hold_payload(reference)
        old = datetime.fromisoformat(reference['replacement']['source_checked_at'])
        restored = {**deepcopy(reference),'revision':3}
        restored['replacement'].update(proof_id='a'*64,source_checked_at=(old+timedelta(hours=2)).isoformat(),
                                      authority_expires_at=(old+timedelta(hours=23)).isoformat())
        validate_payload(restored)
        with self.assertRaisesRegex(ContractError,'newer paired review'):
            validate_restoration(restored,hold,reference)
        restored['replacement']['authority_expires_at'] = (old+timedelta(hours=25)).isoformat()
        validate_payload(restored)
        validate_restoration(restored,hold,reference)
        with self.assertRaisesRegex(ContractError,'exact held scope'):
            validate_restoration(restored,{**hold,'reference_payload_digest':'f'*64},reference)

    def test_review_and_exact_hold_are_valid(self):
        payload = reviewed_payload()
        self.assertEqual(validate_payload(payload),payload)
        self.assertEqual(validate_payload(hold_payload(payload))['revision'],2)
        message = {'schema_version':VERSION,'message_id':str(uuid4()),'kind':'catalog_revision',
                   'subject':'iaia-transfer','audience':'vps-transfer','stream':'iaia-events','sequence':1,
                   'payload':payload,'payload_digest':digest(payload)}
        self.assertEqual(validate_envelope(message),message)
        with self.assertRaises(ContractError):
            validate_envelope({**message,'schema_version':'2.0.0'})

    def test_wrong_scope_same_origin_or_old_row_cannot_substitute(self):
        for change in ('scope','copy','page','source_url','count','eligible','date','expiry'):
            with self.subTest(change=change), self.assertRaises(ContractError):
                payload = reviewed_payload()
                proof = payload['replacement']
                employer, organizer = (proof['citations'][side] for side in ('employer','organizer'))
                if change=='scope':
                    proof['offering_id'] = str(uuid4())
                elif change=='copy':
                    organizer['document_digest'] = employer['document_digest']
                elif change=='page':
                    organizer['pages']['replacement_row'] = 1
                elif change=='source_url':
                    organizer['source_url'] = 'https://[invalid'
                elif change=='count':
                    proof['offering']['replacement']['vacancies']['total'] = 5
                elif change=='eligible':
                    proof['selection_eligible'] = 0
                elif change=='date':
                    proof['source_checked_at'] = '2026-02-04T02:00:00+00:00'
                else:
                    proof['authority_expires_at'] = (datetime.now(timezone.utc)+timedelta(days=2)).isoformat()
                validate_payload(payload)
