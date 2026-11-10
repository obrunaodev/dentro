"""Read configured static URL arguments without executing publisher scripts."""
import re
from datetime import date
from urllib.parse import unquote,urljoin,urlsplit

from .banks import public_url


def validate_literal_link(config):
    """Validate the finite literal-call protocol and optional calendar-date mapping."""
    if (not isinstance(config,dict) or set(config)-{'attribute','function','date_pattern'}
            or not {'attribute','function'}<=config.keys()):
        raise ValueError('Invalid literal link configuration')
    if not isinstance(config['attribute'],str) or not re.fullmatch(r'(?:on[a-z]{1,40}|data-[a-z0-9-]{1,60})',config['attribute']):
        raise ValueError('Invalid literal link attribute')
    if not isinstance(config['function'],str) or not re.fullmatch(r'[A-Za-z_$][A-Za-z0-9_$]{0,79}',config['function']):
        raise ValueError('Invalid literal link callback')
    if 'date_pattern' in config:
        from .source_config import _safe_boundary_pattern
        _safe_boundary_pattern(config['date_pattern'])
        if set(re.compile(config['date_pattern']).groupindex)!={'year','month','day'}:
            raise ValueError('Literal date needs year, month and day captures')


def literal_pdf_link(value, config, base):
    """Return a literal public PDF URL and its observed callback/date evidence."""
    validate_literal_link(config)
    if not public_url(base) or not isinstance(value,str) or not 1<=len(value)<=4096:
        raise ValueError('Missing or oversized literal download event')
    pattern=re.escape(config['function'])+r'''\s*\(\s*(?:'([^'\\\r\n]+)'|"([^"\\\r\n]+)")\s*\)\s*;?'''
    match=re.fullmatch(pattern,value.strip())
    if match is None:
        raise ValueError('Download event is not one static literal call')
    argument=match[1] if match[1] is not None else match[2]
    if any(char.isspace() or ord(char)<32 for char in argument) or any(ord(char)<32 for char in unquote(argument)):
        raise ValueError('Invalid literal download URL')
    target=urljoin(base,argument)
    parsed=urlsplit(target)
    if not public_url(target) or parsed.fragment or not parsed.path.lower().endswith('.pdf'):
        raise ValueError('Download event does not identify a public PDF')
    proof={'attribute':config['attribute'],'function':config['function'],'literal':value,'argument':argument}
    if 'date_pattern' in config:
        matches=list(re.finditer(config['date_pattern'],parsed.path))
        if len(matches)!=1:
            raise ValueError('Literal URL has a missing or ambiguous edition date')
        parts=matches[0].groupdict()
        if any(not isinstance(parts[name],str) or re.fullmatch(r'[0-9]{4}' if name=='year' else r'[0-9]{1,2}',parts[name]) is None
               for name in ('year','month','day')):
            raise ValueError('Invalid literal edition date components')
        try:
            observed=date(*(int(parts[name]) for name in ('year','month','day'))).isoformat()
        except ValueError as error:
            raise ValueError('Invalid literal edition date') from error
        proof['date']={'literal':matches[0][0],'pattern':config['date_pattern'],'iso':observed}
    return target,proof
