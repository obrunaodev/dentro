"""Fixture-only independent-worker receipts; these do not qualify an actual vision provider."""
import copy
import math
import unittest

from rebuild.core.encoding import canonical, digest
from rebuild.repair.verification_binding import profile,payload


def worker_profile(label='fixture'):
    value = {'runtime':{'image_id':'sha256:'+'1'*64,'backend':'test-pixel-transport','version':'fixture-1'},
        'model':{'name':'test-only-'+label,'manifest_sha256':digest(label.encode()),'config_sha256':'3'*64,
                 'artifacts':[{'role':'vision','sha256':'4'*64,'bytes':1}]},
        'renderer':{'name':'fixture-render-boundary','version':'fixture-1','configuration':{'dpi':200}},
        'prompt':{'version':1,'sha256':'5'*64},'options':{'max_output_tokens':256}}
    value['profile_digest']=digest(canonical(value))
    return value


def fixture_receipt(raw,page,target,context,identity,transcript,state='transcribed'):
    def rendered(crop):
        scale = 72/200
        pixels = [math.floor(crop[0]/scale),math.floor(crop[1]/scale),math.ceil(crop[2]/scale),math.ceil(crop[3]/scale)]
        return {'requested_crop':list(crop),'actual_crop':[round(n*scale,6) for n in pixels],
                'render_sha256':digest(canonical(['TEST-ONLY-NOT-PIXELS',digest(raw),page,pixels])),
                'width_px':pixels[2]-pixels[0],'height_px':pixels[3]-pixels[1],
                'configuration':identity['renderer']['configuration']}
    value = {'document_sha256':digest(raw),'page':page,'target':rendered(target),'context':rendered(context),
             'profile_digest':identity['profile_digest']}
    value['request_id']=digest(canonical(value))
    response = canonical({'transcript':transcript}).decode()
    value.update(raw_response=response,raw_response_sha256=digest(response.encode()),transcript=transcript,state=state,issues=[])
    return value


class PixelReceiptBinding(unittest.TestCase):
    def setUp(self):
        self.identity = worker_profile()
        self.region = {'target':[10.,10.,20.,20.],'context':[0.,0.,30.,30.]}
        self.raw = b'TEST-NOT-PDF'
        self.receipt = fixture_receipt(self.raw,1,self.region['target'],self.region['context'],self.identity,'18ª')
        self.source = {'content_digest':digest(self.raw),'page':1}

    def test_exact_profile_and_receipt_keep_unaltered_text(self):
        self.assertEqual(profile(self.identity),self.identity)
        actual = payload(self.receipt,self.source,self.region,self.identity,(100,100))
        self.assertEqual(actual['transcript'],'18ª')
        self.assertNotIn('request_id',actual)
        self.assertNotIn('requested_crop',actual['target'])

    def test_source_context_crop_and_accepted_json_are_rejected(self):
        for field,value in [('document_sha256','0'*64),('page',2),('request_id','0'*64),('accepted',True)]:
            changed = copy.deepcopy(self.receipt)
            changed[field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):
                payload(changed,self.source,self.region,self.identity,(100,100))
        changed = copy.deepcopy(self.receipt)
        changed['target']=changed['context']
        with self.assertRaises(ValueError):
            payload(changed,self.source,self.region,self.identity,(100,100))

    def test_same_engine_and_mutated_profile_are_rejected(self):
        changed = copy.deepcopy(self.identity)
        changed['runtime']['backend']='tesseract'
        changed['profile_digest']=digest(canonical({k:v for k,v in changed.items() if k!='profile_digest'}))
        with self.assertRaises(ValueError):
            profile(changed)
        changed['runtime']['backend']='another-runtime'
        with self.assertRaises(ValueError):
            profile(changed)

    def test_distinct_requests_same_pixels_keep_one_payload_identity(self):
        another = {'target':[10.01,10.01,20.01,20.01],'context':self.region['context']}
        changed = fixture_receipt(self.raw,1,another['target'],another['context'],self.identity,'18ª')
        first = payload(self.receipt,self.source,self.region,self.identity,(100,100))
        second = payload(changed,self.source,another,self.identity,(100,100))
        self.assertEqual(first,second)


if __name__=='__main__':
    unittest.main()
