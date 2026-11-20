"""Qualify legal journal dates using TRF5's calendar and publication rule."""
from datetime import date, timedelta
import re

from rebuild.blind.handoff_html import normalized
from rebuild.listings.range_archive import _nodes, _selector, _url, read_archive_html
from rebuild.listings.range_http import SourceFailure
from rebuild.listings.range_trf5_form import HOME, MONTHS, _label, _unique


CALENDAR = HOME + 'index.php/feriados'
RESOLUTION = ('https://arquivos.trf5.jus.br/TRF5/Legislacao%20Resolucoes/2011/10/26/'
              '20111026RESOLUCAON29DE26DEOUTUBRODE2011.PDF')
RANGE = re.compile(r'(?:(\d{2})(?:\.(\d{2})\.(20\d{2}))? a )?(\d{2})\.(\d{2})\.(20\d{2})\s+\(')


def calendar_link(home):
    """Read the official court calendar link from the owned court homepage."""
    links = {_url(node, HOME) for node in read_archive_html(home).links
             if normalized(_label(node)) == 'feriados' and 'href' not in node['ambiguous_attrs']}
    if CALENDAR not in links:
        raise SourceFailure('trf5_calendar_link_unverified')
    return CALENDAR


def read_calendar(response):
    """Parse the current court year, holidays and full-day court closures."""
    if response.url != CALENDAR:
        raise SourceFailure('trf5_calendar_redirected')
    reader = read_archive_html(response)
    heading = _unique(_nodes(reader, _selector('h1.site-title')))
    match = re.fullmatch(r'feriados e pontos facultativos [—–-] ano de (20\d{2})', normalized(_label(heading)))
    if match is None:
        raise SourceFailure('trf5_calendar_year_unverified')
    year = int(match[1])
    holidays = set()
    for section, caption in [('titulo-feriados', 'feriados'), ('titulo-pontos', 'pontos facultativos')]:
        card = _unique(_nodes(reader, ('section', None, None, 'aria-labelledby', section)))
        table = _unique(_nodes(reader, _selector('table.data-table'), card))
        if [normalized(_label(node)) for node in _nodes(reader, _selector('th[scope=col]'), table)] != ['mes', caption]:
            raise SourceFailure('trf5_calendar_columns_unverified')
        months = _closure_rows(reader, table, year, holidays)
        if caption == 'feriados' and months != set(MONTHS):
            raise SourceFailure('trf5_calendar_months_incomplete')
    return year, holidays


def _closure_rows(reader, table, year, holidays):
    months = set()
    for row in _nodes(reader, _selector('tr'), table):
        headings = _nodes(reader, _selector('th[scope=row]'), row)
        if not headings:
            continue
        name = normalized(_label(_unique(headings)))
        if name not in MONTHS or name in months:
            raise SourceFailure('trf5_calendar_month_unverified')
        months.add(name)
        month = MONTHS.index(name) + 1
        cell = _unique(_nodes(reader, _selector('td'), row))
        notices = _nodes(reader, _selector('li'), cell) or [cell]
        for notice in notices:
            match = RANGE.match(normalized(_label(notice)))
            if match is None:
                raise SourceFailure('trf5_calendar_closure_unverified')
            first, start_month, start_year, day, end_month, end_year = match.groups()
            end = date(int(end_year), int(end_month), int(day))
            start = date(int(start_year or end_year), int(start_month or end_month), int(first or day))
            if start.year != year or start.month != month or end.year != year or not 0 <= (end - start).days <= 14:
                raise SourceFailure('trf5_calendar_closure_range_unverified')
            holidays.update(start + timedelta(days=offset) for offset in range((end - start).days + 1))
    return months


def legal_day(available, calendar):
    """Return the first verified working day following the printed availability date."""
    year, holidays = calendar
    for offset in range(1, 15):
        day = available + timedelta(days=offset)
        if day.year != year:
            return None
        if day.weekday() < 5 and day not in holidays:
            return day
    return None
