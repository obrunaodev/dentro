"""Validate trusted pixel-worker receipts and separate request metadata from payload identity."""
import math
import re

from rebuild.institutions.source import canonical,digest


def _sha(value):
    return isinstance(value,str) and re.fullmatch(r'[a-f0-9]{64}',value) is not None


def profile(value):
    """Validate the configured worker's immutable model, renderer, prompt and runtime identity."""
    keys = {'runtime','model','renderer','prompt','options','profile_digest'}
    if type(value) is not dict or set(value)!=keys or len(canonical(value))>32768:
        raise ValueError('Bounded trusted pixel-verifier profile required')
    identity = {key:item for key,item in value.items() if key!='profile_digest'}
    if digest(canonical(identity))!=value['profile_digest']:
        raise ValueError('Pixel-verifier profile digest differs')
    runtime,model,renderer,prompt,options = (value[key] for key in ('runtime','model','renderer','prompt','options'))
    if (type(runtime) is not dict or set(runtime)!={'image_id','backend','version'}
            or not isinstance(runtime['image_id'],str) or not re.fullmatch(r'sha256:[a-f0-9]{64}',runtime['image_id'])
            or not isinstance(runtime['backend'],str) or not 1<=len(runtime['backend'])<=80
            or re.search(r'tesseract|docling|ocr',runtime['backend'],re.I)
            or not isinstance(runtime['version'],str) or not 1<=len(runtime['version'])<=120):
        raise ValueError('Independent immutable pixel runtime required')
    if (type(model) is not dict or set(model)!={'name','manifest_sha256','config_sha256','artifacts'}
            or not isinstance(model['name'],str) or not 1<=len(model['name'])<=160
            or not _sha(model['manifest_sha256']) or not _sha(model['config_sha256'])
            or type(model['artifacts']) is not list or not 1<=len(model['artifacts'])<=32):
        raise ValueError('Verified pixel-model artifact identity required')
    for artifact in model['artifacts']:
        if (type(artifact) is not dict or set(artifact)!={'role','sha256','bytes'}
                or not isinstance(artifact['role'],str) or not 1<=len(artifact['role'])<=80
                or not _sha(artifact['sha256']) or type(artifact['bytes']) is not int or artifact['bytes']<=0):
            raise ValueError('Bounded model artifact manifest required')
    if (type(renderer) is not dict or set(renderer)!={'name','version','configuration'}
            or not all(isinstance(renderer[key],str) and 1<=len(renderer[key])<=120 for key in ('name','version'))
            or type(renderer['configuration']) is not dict or renderer['configuration'].get('dpi')!=200
            or type(prompt) is not dict or set(prompt)!={'version','sha256'}
            or type(prompt['version']) is not int or prompt['version']<1 or not _sha(prompt['sha256'])
            or type(options) is not dict or type(options.get('max_output_tokens')) is not int
            or not 1<=options['max_output_tokens']<=256):
        raise ValueError('Bounded pixel renderer, prompt and output options required')
    return value


def _render(value,requested,configuration,dimensions):
    keys = {'requested_crop','actual_crop','render_sha256','width_px','height_px','configuration'}
    if (type(value) is not dict or set(value)!=keys or value['requested_crop']!=requested
            or value['configuration']!=configuration or not _sha(value['render_sha256'])
            or any(type(value[key]) is not int or not 1<=value[key]<=20000 for key in ('width_px','height_px'))):
        raise ValueError('Exact target/context pixel receipt required')
    actual = value['actual_crop']
    if type(actual) is not list or len(actual)!=4 or any(type(n) not in (int,float) or not math.isfinite(n) for n in actual):
        raise ValueError('Finite original-page render crop required')
    scale = 72/configuration['dpi']
    expected = [round(math.floor(requested[index]/scale)*scale,6) if index<2
                else round(math.ceil(requested[index]/scale)*scale,6) for index in range(4)]
    if (not 0<=actual[0]<actual[2]<=dimensions[0]+scale or not 0<=actual[1]<actual[3]<=dimensions[1]+scale
            or any(not 0<=requested[index]-actual[index]<scale+1e-6 for index in (0,1))
            or any(not 0<=actual[index]-requested[index]<scale+1e-6 for index in (2,3))
            or abs((actual[2]-actual[0])/scale-value['width_px'])>1e-4
            or abs((actual[3]-actual[1])/scale-value['height_px'])>1e-4):
        raise ValueError('Rendered pixels do not round out the exact requested region')
    if actual!=expected:
        raise ValueError('Rendered crop differs from the original-page pixel lattice')
    return {key:item for key,item in value.items() if key!='requested_crop'}


def payload(value,context,region,worker_profile,dimensions):
    """Validate the actual pixel-only worker result without accepting an approval field."""
    keys = {'document_sha256','page','target','context','profile_digest','request_id','raw_response',
            'raw_response_sha256','transcript','state','issues'}
    if (type(value) is not dict or set(value)!=keys or len(canonical(value))>65536
            or value['document_sha256']!=context['content_digest'] or type(value['page']) is not int or value['page']!=context['page']
            or value['profile_digest']!=worker_profile['profile_digest'] or value['state'] not in ('transcribed','unresolved','unavailable')
            or not isinstance(value['raw_response'],str) or len(value['raw_response'].encode())>4096
            or digest(value['raw_response'].encode())!=value['raw_response_sha256']
            or value['transcript'] is not None and (not isinstance(value['transcript'],str) or len(value['transcript'].encode())>4096)
            or type(value['issues']) is not list):
        raise ValueError('Bounded source-bound independent pixel response required')
    configuration = worker_profile['renderer']['configuration']
    target = _render(value['target'],region['target'],configuration,dimensions)
    surrounding = _render(value['context'],region['context'],configuration,dimensions)
    binding = {key:value[key] for key in ('document_sha256','page','target','context','profile_digest')}
    if value['request_id']!=digest(canonical(binding)):
        raise ValueError('Pixel-verifier request identity differs')
    # Request coordinates live in aliases. Equal actual pixels/runtime/output
    # remain one payload even when two exact requests round to the same pixels.
    result = {key:item for key,item in value.items() if key not in ('request_id','target','context')}
    result.update(target=target,context=surrounding)
    return result


def retained(value,context,region,worker_profile,dimensions):
    """Revalidate cached physical evidence against the current exact request without inference."""
    receipt = dict(value)
    receipt['target']={**value['target'],'requested_crop':region['target']}
    receipt['context']={**value['context'],'requested_crop':region['context']}
    binding = {key:receipt[key] for key in ('document_sha256','page','target','context','profile_digest')}
    receipt['request_id']=digest(canonical(binding))
    if payload(receipt,context,region,worker_profile,dimensions)!=value:
        raise ValueError('Cached pixel payload differs from the physical request')
    return value
