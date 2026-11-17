"""Validate native candidates independently from HTTP, leases or catalog facts."""
import math

from rebuild.institutions.source import canonical, digest

CONFIGURATION = {'format_version': 1, 'region': 'full-page', 'encoding': 'UTF-8'}
CONFIGURATION_DIGEST = digest(canonical(CONFIGURATION))


def cache_key(content_digest, page, method_name, method_version, configuration_digest):
    """Identify extraction work without account, source observation or decision policy."""
    if (not all(isinstance(value, str) and value for value in (content_digest, method_name, method_version, configuration_digest))
            or type(page) is not int or not 1 <= page <= 2000):
        raise ValueError('Valid extraction cache identity required')
    return digest(canonical([content_digest, page, 'full-page', method_name, method_version, configuration_digest]))


def decide(candidate, context, page):
    """Accept bounded native word evidence only; preserve unresolved output for later repair."""
    required = {'format_version','document_sha256','page','page_count','width','height','units','method','words','issues','state'}
    if type(candidate) is not dict or set(candidate) != required or len(canonical(candidate)) > 8*1024*1024:
        raise ValueError('Invalid bounded native candidate')
    if (candidate['format_version'] != 1 or type(candidate['format_version']) is not int
            or candidate['document_sha256'] != context['content_digest'] or type(candidate['page']) is not int
            or candidate['page'] != page or candidate['page_count'] != context['page_count']
            or candidate['units'] != 'pt' or candidate['method'] != {'name': context['method_name'], 'version': context['method_version']}
            or candidate['state'] not in ('native_candidate','unresolved')
            or type(candidate['words']) is not list or len(candidate['words']) > 100000
            or type(candidate['issues']) is not list or len(candidate['issues']) > 100):
        raise ValueError('Native result differs from its leased input/configuration')
    dimensions = (candidate['width'], candidate['height'])
    if any(type(value) not in (int,float) or not math.isfinite(value) or not 0 < value <= 1000000 for value in dimensions):
        raise ValueError('Invalid native page dimensions')
    issues = list(candidate['issues'])
    for order, word in enumerate(candidate['words']):
        if (type(word) is not dict or set(word) != {'order','text','bbox'} or type(word['order']) is not int
                or word['order'] != order or not isinstance(word['text'], str) or not 0 < len(word['text']) <= 10000
                or type(word['bbox']) is not list or len(word['bbox']) != 4
                or any(type(n) not in (int,float) or not math.isfinite(n) for n in word['bbox'])):
            raise ValueError('Invalid native word or coordinate evidence')
        x0,y0,x1,y1 = word['bbox']
        if not 0 <= x0 <= x1 <= dimensions[0] or not 0 <= y0 <= y1 <= dimensions[1]:
            issues.append({'code': 'word_bbox_outside_page'})
        if '\ufffd' in word['text'] or any(ord(c)<32 or 0xD800<=ord(c)<=0xDFFF for c in word['text']):
            issues.append({'code': 'native_encoding_unresolved'})
    accepted = candidate['state']=='native_candidate' and bool(candidate['words']) and not issues
    return {'rule_version': 1, 'state': 'native_evidence' if accepted else 'unresolved',
            'next_step': 'scope_validation' if accepted else 'native_repair', 'issues': issues[:100],
            'reading_order': 'tool_order_only', 'fact_approval': False}
