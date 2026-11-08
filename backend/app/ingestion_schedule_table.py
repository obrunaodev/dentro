"""Read unambiguous registration rows from native two-column schedule tables."""
import re
from datetime import date, datetime, time

from .lifecycle import BRAZIL, _normalized


def schedule_registration_rows(text):
    """Return cited registration intervals when column positions prove their row ownership."""
    lines = text.splitlines()
    header = next((i for i, line in enumerate(lines)
                   if re.search(r'\batividade\b', _normalized(line))
                   and re.search(r'\bdatas? previstas?\b', _normalized(line))), None)
    if header is None:
        return []
    match = re.search(r'datas?\s+previstas?', lines[header], re.I)
    if match is None or match.start() < 20:
        return []
    column = match.start()
    results = []
    for index in range(header + 2, len(lines)):
        cells = re.split(r'\s{2,}', lines[index].strip(), maxsplit=1)
        left = _normalized(cells[0])
        if not re.fullmatch(r'periodo de solicitacao de inscricoes', left):
            continue
        previous = lines[index - 1]
        if previous[:column - 3].strip():
            continue
        interval = re.fullmatch(r'\s*(\d{1,2})/(\d{1,2})\s+a\s+(\d{1,2})/(\d{1,2})/(\d{4})\s*', previous.strip())
        if interval is None:
            continue
        if len(cells) != 2 or index + 1 >= len(lines) or lines[index + 1][:column - 20].strip():
            continue
        hours = _normalized(cells[1] + ' ' + lines[index + 1].strip())
        clock = re.search(r'das\s+(\d{1,2})\s+horas?\s+do primeiro dia\s+as\s+(\d{1,2})\s+horas?\s+do ultimo dia', hours)
        if clock is None or int(clock[1]) > 23 or int(clock[2]) > 23:
            continue
        try:
            start = date(int(interval[5]), int(interval[2]), int(interval[1]))
            end = date(int(interval[5]), int(interval[4]), int(interval[3]))
        except ValueError:
            continue
        if start > end:
            continue
        passage = '\n'.join(lines[index - 1:index + 2])
        results.append((passage, datetime.combine(start, time(int(clock[1])), BRAZIL).isoformat(),
                        datetime.combine(end, time(int(clock[2])), BRAZIL).isoformat()))
    return results
