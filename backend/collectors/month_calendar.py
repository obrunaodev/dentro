"""Verify a complete observed calendar grid before advancing a monthly listing."""
import calendar
import re

from .date_partitions import month_request_context,publication_day


def validate_month_calendar(config):
    """Validate structural calendar and literal month/year evidence rules."""
    if not isinstance(config,dict) or set(config)!={'day_selector','month_pattern','year_pattern'}:
        raise ValueError('Invalid month calendar evidence configuration')
    from .listing_records import validate_record_reader
    from .source_config import _safe_boundary_pattern
    validate_record_reader({'record':config['day_selector'],'link':{'tag':'a'},'kind':'publication'})
    for name in ('month','year'):
        pattern=config[name+'_pattern']
        _safe_boundary_pattern(pattern)
        if set(re.compile(pattern).groupindex)!={name}:
            raise ValueError('Calendar pattern requires its matching period capture')


def calendar_exhaustion(body, source, cursor, records, metadata):
    """Require the requested period, all days and all visible publication cells before completion."""
    if not isinstance(body,bytes) or not isinstance(source,dict) or not isinstance(records,list) or not isinstance(metadata,dict):
        raise ValueError('Invalid calendar evidence input')
    config=source['config']['month_calendar']
    validate_month_calendar(config)
    context=month_request_context(cursor)
    from .html_encoding import strict_html
    from .listing_records import ListingTree,elements,_matches,_text
    text=strict_html(body)
    for name in ('year','month'):
        matches=list(re.finditer(config[name+'_pattern'],text))
        if len(matches)!=1 or matches[0][name] is None or not matches[0][name].isascii() or not matches[0][name].isdigit():
            raise ValueError('Calendar period evidence missing or ambiguous')
        expected=context['publication_year' if name=='year' else 'publication_month_number']
        if len(matches[0][name])>4 or int(matches[0][name])!=int(expected):
            raise ValueError('Publisher calendar period differs from requested month')
    tree=ListingTree();tree.feed(text)
    scope={key:source['config'][setting] for key,setting in (('tag','listing_tag'),('class','listing_class')) if setting in source['config']}
    roots=[node for node in elements(tree.root) if _matches(node,scope)]
    if len(roots)!=1:
        raise ValueError('Calendar root missing or ambiguous')
    cells=[node for node in elements(roots[0]) if _matches(node,config['day_selector'])]
    days=[];linked=[]
    for cell in cells:
        value=_text(cell)
        if not value:
            continue
        if re.fullmatch('[0-9]{1,2}',value) is None:
            raise ValueError('Calendar day cell is not a single visible date')
        number=int(value);days.append(number)
        anchors=[node for node in elements(cell) if node.tag=='a']
        if len(anchors)>1:
            raise ValueError('Calendar day has ambiguous publications')
        if anchors:
            linked.append(number)
    year,month=int(context['publication_year']),int(context['publication_month_number'])
    if sorted(days)!=list(range(1,calendar.monthrange(year,month)[1]+1)):
        raise ValueError('Calendar is incomplete or repeats a day')
    dates=[publication_day(record.get('published_at')) for record in records]
    if (any(day.year!=year or day.month!=month for day in dates)
            or sorted(day.day for day in dates)!=sorted(linked) or metadata.get('next_url') is not None):
        raise ValueError('Calendar publication cells are not completely represented')
    return {**metadata,'exhaustion':'explicit_end','calendar_evidence':{
        'month':context['publication_month'],'days':len(days),'publication_cells':len(linked)}}
