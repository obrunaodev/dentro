"""Bound monthly listing cursors to their frozen catalog window."""
import calendar
import re
from datetime import date,datetime

from .catalog_scope import CATALOG_YEARS


def monthly_cursor(cursor):
    """Validate and normalize a persisted month without expanding its requested window."""
    if not isinstance(cursor,dict) or any(not isinstance(cursor.get(key),str) for key in ('start_date','end_date')):
        raise ValueError('Monthly traversal requires a frozen date window')
    start,end=(date.fromisoformat(cursor[key]) for key in ('start_date','end_date'))
    if (cursor['start_date'],cursor['end_date'])!=(start.isoformat(),end.isoformat()):
        raise ValueError('Monthly window requires canonical ISO dates')
    if start>end or end.year<=CATALOG_YEARS:
        raise ValueError('Invalid monthly search window')
    earliest=date(end.year-CATALOG_YEARS,end.month,min(end.day,calendar.monthrange(end.year-CATALOG_YEARS,end.month)[1]))
    if start<earliest:
        raise ValueError('Monthly search exceeds the catalog window')
    if 'publication_date' in cursor:
        raise ValueError('Daily cursor cannot become a monthly cursor')
    value=cursor.get('publication_month',start.replace(day=1).isoformat())
    if not isinstance(value,str) or re.fullmatch(r'[0-9]{4}-[0-9]{2}-01',value) is None:
        raise ValueError('Invalid publication month')
    month=date.fromisoformat(value)
    if not start.replace(day=1)<=month<=end.replace(day=1):
        raise ValueError('Publication month is outside the search window')
    if 'publication_month' not in cursor and any(key in cursor for key in ('next_url','cursor_values','pagination_evidence')):
        raise ValueError('Monthly continuation has no partition receipt')
    return {**cursor,'publication_month':value}


def month_request_context(cursor):
    """Expose numeric month/year and clipped request bounds from a validated partition."""
    cursor=monthly_cursor(cursor)
    first=date.fromisoformat(cursor['publication_month'])
    last=first.replace(day=calendar.monthrange(first.year,first.month)[1])
    return {**cursor,'publication_year':str(first.year),'publication_month_number':str(first.month),
            'publication_month_padded':f'{first.month:02d}',
            'partition_from_date':first.isoformat(),'partition_to_date':last.isoformat(),
            'from_date':max(cursor['start_date'],first.isoformat()),'to_date':min(cursor['end_date'],last.isoformat())}


def partition_key(source, cursor):
    """Keep monthly proof and cycle detection separate from daily or unpartitioned pages."""
    if not isinstance(source,dict) or not isinstance(cursor,dict):
        raise ValueError('Invalid partition identity input')
    if source['config'].get('date_partition')=='month':
        return 'month:'+monthly_cursor(cursor)['publication_month']
    return cursor.get('publication_date')


def following_month(source, cursor):
    """Advance one calendar month and discard only the previous partition's page position."""
    if not isinstance(source,dict):
        raise ValueError('Invalid monthly source')
    cursor=monthly_cursor(cursor)
    month=date.fromisoformat(cursor['publication_month'])
    if month.year==9999 and month.month==12:
        return None
    following=date(month.year+(month.month==12),month.month%12+1,1)
    if following>date.fromisoformat(cursor['end_date']):
        return None
    cleared={'listing_cache','next_url','cursor_values','previous_page_sha256','pagination_evidence'}
    return {**{key:value for key,value in cursor.items() if key not in cleared},
            'publication_month':following.isoformat(),'page':source['config'].get('pagination',{}).get('start',1)}


def publication_day(value):
    """Parse a publisher date or timestamp at the external-data boundary."""
    if not isinstance(value,str):
        raise ValueError('Monthly publication has no date')
    return datetime.fromisoformat(value.replace('Z','+00:00')).date() if len(value)>10 else date.fromisoformat(value)


def monthly_records(cursor, records):
    """Validate all returned dates before retaining only records inside the requested window."""
    if not isinstance(records,list) or any(not isinstance(item,dict) for item in records):
        raise ValueError('Invalid monthly publication records')
    cursor=monthly_cursor(cursor)
    retained=[]
    for item in records:
        day=publication_day(item.get('published_at')).isoformat()
        if day[:7]!=cursor['publication_month'][:7]:
            raise ValueError('Publisher returned a different publication month')
        if cursor['start_date']<=day<=cursor['end_date']:
            retained.append(item)
    return retained
