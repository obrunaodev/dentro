"""Bind a short-lived owned runtime permit to an exact rendered Qwen request."""
from dataclasses import dataclass, field
import re
import time

from rebuild.native.adapter import NativeExtractionError
from rebuild.native.pixel_vision import (MAX_RESPONSE, PixelVisionProvider, _BoundaryError, _canonical,
                                        _check_runtime, _digest, _json, _request, _transcript)

_ADMISSION_PATH='/dentro/admission'
_CHAT_PATH='/dentro/chat'
_PREFLIGHT_SECONDS=15
_UNAVAILABLE_BACKOFF=30


@dataclass(frozen=True)
class AdmissionWait:
    """Record a trusted wait or an unavailable preflight without charging a model attempt."""
    outcome: str
    receipt: dict
    seconds: int


@dataclass(frozen=True)
class AdmissionPermit:
    """Keep the one-use gateway capability in memory and retain only its digest."""
    receipt: dict
    expires_at: float
    secret: str = field(repr=False)


def unavailable(reason):
    """Distinguish a failed preflight from a positive capacity wait receipt."""
    return AdmissionWait('unavailable',{'reason':reason,'trusted_no_start':False},_UNAVAILABLE_BACKOFF)


def _read_admission(value,binding,started):
    common={'version','binding','decision','started'}
    returned=value.get('binding') if type(value) is dict else None
    if (type(returned) is not dict or type(returned.get('page')) is not int or returned!=binding
            or type(value.get('version')) is not int or value['version']!=1 or value.get('started') is not False):
        return unavailable('unbound_admission_receipt')
    decision=value.get('decision')
    if decision in ('busy','held') and set(value)==common|{'retry_after_seconds'}:
        seconds=value['retry_after_seconds']
        if type(seconds) is int and 5<=seconds<=300:
            reason='capacity_busy' if decision=='busy' else 'admission_held'
            return AdmissionWait('waiting',{'reason':reason,'trusted_no_start':True,'response':value},seconds)
    if decision=='admitted' and set(value)==common|{'expires_in_seconds','permit'}:
        expires,secret=value['expires_in_seconds'],value['permit']
        if type(expires) is int and 1<=expires<=30 and isinstance(secret,str) and re.fullmatch(r'[A-Za-z0-9_-]{32,256}',secret):
            elapsed_until=started+expires
            if time.monotonic()<elapsed_until:
                receipt={key:item for key,item in value.items() if key!='permit'}
                return AdmissionPermit({**receipt,'permit_sha256':_digest(secret.encode())},elapsed_until,secret)
    return unavailable('invalid_or_expired_admission_receipt')


def _transcript_or_refusal(raw,model):
    if _json(raw)=={'outcome':'refused','model':model}:
        raise _BoundaryError('provider_refused',raw)
    return _transcript(raw,model)


class GuardedPixelVisionProvider(PixelVisionProvider):
    """Use only a trusted gateway that atomically admits and consumes exact model permits."""

    def transcribe(self,*args,**kwargs):
        """Require the persisted-intent worker for every guarded model request."""
        raise NativeExtractionError('Guarded pixel dispatch requires a current exact intent')

    def prepare(self,raw,page,target,context):
        """Render and serialize before admission so charging covers only possible model work."""
        return self._prepare(raw,page,target,context)

    def admit(self,intent,token,pixels):
        """Ask the configured admission authority about this exact physical request and lease."""
        if not self._admitted:
            return unavailable('runtime_disabled')
        binding={key:pixels.binding[key] for key in ('document_sha256','page','profile_digest')}
        binding.update(intent_id=intent['intent_id'],physical_key=intent['physical_key'],lease_token=str(token),
                       request_id=_digest(_canonical(pixels.binding)),
                       target_render_sha256=pixels.binding['target']['render_sha256'],
                       context_render_sha256=pixels.binding['context']['render_sha256'])
        deadline=min(pixels.deadline,time.monotonic()+_PREFLIGHT_SECONDS)
        try:
            _check_runtime(self._endpoint,self._pins,deadline)
            started=time.monotonic()
            reply=_json(_request(self._endpoint,_ADMISSION_PATH,_canonical({'version':1,'binding':binding}),deadline,MAX_RESPONSE))
        except _BoundaryError as error:
            return unavailable('admission_'+error.code)
        return _read_admission(reply,binding,started)

    def dispatch(self,pixels,permit):
        """Send pixels once through the owned permit-consuming gateway after the worker commits its charge."""
        def send():
            if time.monotonic()>=permit.expires_at:
                raise _BoundaryError('admission_permit_expired_after_charge')
            return _request(self._endpoint,_CHAT_PATH,pixels.body,pixels.deadline,MAX_RESPONSE,
                            headers={'X-Dentro-Permit':permit.secret,
                                     'X-Dentro-Request-Id':permit.receipt['binding']['request_id']})
        return self._response(pixels.binding,send,parse=_transcript_or_refusal,null_issue='target_unreadable')
