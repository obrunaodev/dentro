"""Read one reviewed before-and-after public employment table replacement."""

from datetime import date
from itertools import groupby
import math
import re
import unicodedata

from rebuild.core.text import normalized
from rebuild.catalog.identity import MONTHS


SECTIONS = ('heading','previous_marker','previous_header','previous_row','replacement_marker',
            'continuation_header','replacement_header','replacement_row','signature','seal')
_HEADER = 'emprego publico requisito ac pcd ppp jornada local da vaga remuneracao'
_CONTINUATION = 'vagas jornada local da vaga remuneracao emprego publico requisitos ac pcd ppp'
_HEADING = (r'(?P<ordinal>PRIMEIRA|SEGUNDA|TERCEIRA|QUARTA|QUINTA|SEXTA|SÉTIMA|OITAVA|NONA|DÉCIMA) '
            r'RETIFICAÇÃO DO EDITAL DO CONCURSO PÚBLICO (?P<issuer>[\w-]+) N[º°.O] (?P<edition>[0-9]+/[0-9]{4})')
_NUMBER = r'(?:0|[1-9][0-9]{0,4})'
_ROW = re.compile(rf'(?P<open>{_NUMBER}|-) (?P<pcd>{_NUMBER}|-) (?P<ppp>{_NUMBER}|-) '
                  rf'(?P<hours>{_NUMBER}) h/s (?P<city>[A-Za-zÀ-ÿ]+(?:[ -][A-Za-zÀ-ÿ]+){{0,8}}) '
                  r'R\$\s*(?P<pay>[1-9][0-9]{0,2}(?:\.[0-9]{3})*,[0-9]{2})',re.I)


def rectangle(box):
    """Validate a finite PDF-point rectangle before using it to select words or pixels."""
    if (type(box) is not list or len(box)!=4 or any(type(value) not in (int,float) or not math.isfinite(value)
            or not 0<=value<=2000 for value in box) or not (box[0]<box[2] and box[1]<box[3])):
        raise ValueError('Bounded PDF-point evidence rectangle required')
    return box


def region(page, box):
    """Resolve the exact native word coordinates in a bounded reviewed rectangle."""
    x0,y0,x1,y1 = rectangle(box)
    if page['state']!='native_evidence' or x1>page['width'] or y1>page['height']:
        raise ValueError('Current native words and in-page rectangle required')
    words = [word for word in page['words'] if x0<=word['bbox'][0] and y0<=word['bbox'][1]
             and word['bbox'][2]<=x1 and word['bbox'][3]<=y1]
    if not 1<=len(words)<=100:
        raise ValueError('One bounded region of exact native words is required')
    by_line = sorted(words,key=lambda word:(round(word['bbox'][1]),word['bbox'][0]))
    lines = [list(line) for _,line in groupby(by_line,key=lambda word:round(word['bbox'][1]))]
    return {'page':page['page'],'box':box,'candidate_id':page['candidate_id'],'decision_id':page['decision_id'],
            'decision_digest':page['decision_digest'],'word_orders':[word['order'] for word in by_line],
            'text':' '.join(word['text'] for word in by_line),'lines':lines}


def _text(value):
    return ' '.join(unicodedata.normalize('NFC',value).replace('–','-').replace('—','-').split())


def _edition(value):
    return tuple(map(int,value.split('/')))


def _identity(parts, opening, issuer, published):
    headline = re.fullmatch(_HEADING,_text(parts['heading']['text']),re.I)
    signed = re.fullmatch(r'[\wÀ-ÿ]+(?:[ -][\wÀ-ÿ]+){0,8} \([A-Z]{2}\), ([0-9]{1,2}) de ([\wÀ-ÿ]+) de ([0-9]{4})\.',
                          _text(parts['signature']['text']),re.I)
    # A footer with only "Processo nº ..." has no act identifier.
    seal = re.fullmatch(r'Referência: Processo n[º°.o] ([0-9]+(?:\.[0-9]+){1,3}/[0-9]{4}-[0-9]{2}) '
                        r'SEI n[º°.o] ([1-9][0-9]{5,19})',
                        _text(parts['seal']['text']),re.I)
    if (headline is None or signed is None or seal is None or normalized(headline['issuer'])!=normalized(issuer)
            or _edition(headline['edition'])!=_edition(opening['number'])):
        raise ValueError('The paired amendment must identify the opening and its individual SEI document')
    day,month,year = signed.groups()
    signing = date(int(year),MONTHS.index(month.casefold())+1,int(day)).isoformat()
    if not opening['act_date']<=signing<=published:
        raise ValueError('Amendment signing lies outside the opening and publication dates')
    return {'ordinal':headline['ordinal'].lower(),'signed_on':signing,'process':seal[1],'sei_document':seal[2]}


def _structure(parts):
    values = [parts[name] for name in SECTIONS]
    if any(a['page']>b['page'] or (a['page']==b['page'] and a['box'][3]>b['box'][1])
           for a,b in zip(values,values[1:])):
        raise ValueError('Review passages must follow their physical before-and-after order')
    previous,replacement,continuation = (parts[name] for name in ('previous_marker','replacement_marker','continuation_header'))
    first,second = (parts[name] for name in ('previous_row','replacement_row'))
    if (parts['heading']['page']!=1 or previous['page']>=first['page'] or first['page']>=replacement['page']
            or replacement['page']+1!=second['page'] or continuation['page']!=second['page']
            or parts['signature']['page']!=parts['seal']['page']
            or not normalized(previous['text']).startswith('onde se le: 2.1. ')
            or not normalized(replacement['text']).startswith('leia-se: 2.1. ')
            or normalized(replacement['text'])[len('leia-se: '):]!=normalized(previous['text'])[len('onde se le: '):]
            or not re.search(r'\bquadro ii\b',normalized(replacement['text']))
            or normalized(continuation['text'])!=_CONTINUATION):
        raise ValueError('An exact replacement marker, matching table clause and next-page continuation are required')


def _values(title, text):
    match = _ROW.fullmatch(_text(text))
    if match is None or not 1<=len(title)<=120 or not 1<=int(match['hours'])<=168:
        raise ValueError('A complete printed vacancy row is required')
    counts = {field:0 if match[field]=='-' else int(match[field]) for field in ('open','pcd','ppp')}
    if not sum(counts.values()):
        raise ValueError('A vacancy row must give at least one vacancy')
    return {'title':title,'workplace':match['city'],'weekly_hours':int(match['hours']),
            'salary_brl_cents':int(match['pay'].translate(str.maketrans('','','.,'))),
            'vacancies':{'total':sum(counts.values()),'open':counts['open'],'pcd':counts['pcd'],'ppp':counts['ppp']}}


def native_row(header, row):
    """Derive title, counts, hours, location and salary from one literal aligned native row."""
    if (normalized(header['text'])!=_HEADER or header['page']!=row['page'] or header['box'][3]>row['box'][1]
            or len(header['lines'])!=1 or len(header['lines'][0])!=11):
        raise ValueError('The nominated row must sit beneath one exact named table header')
    names, = header['lines']
    words = sorted((word for line in row['lines'] for word in line),key=lambda word:word['bbox'][0])
    title_bound = (names[1]['bbox'][2]+names[2]['bbox'][0])/2
    title_words = [word for word in words if word['bbox'][2]<title_bound]
    right = [word for word in words if word['bbox'][0]>=names[3]['bbox'][0]-10]
    value = _values(' '.join(word['text'] for word in title_words),' '.join(word['text'] for word in right))
    selected = title_words + right
    # Native baselines can differ by a fraction of a point across cells of the same row.
    if max(word['bbox'][1] for word in selected)>=min(word['bbox'][3] for word in selected):
        raise ValueError('The title and selected values lack one common physical row band')
    if len(right)<8 or any(not abs(right[index]['bbox'][0]-names[head]['bbox'][0])<12
                           for index,head in ((0,3),(1,4),(2,5),(3,6),(5,7))):
        raise ValueError('The selected vacancy values do not align with their named columns')
    salary = [word for word in right if word['text'].startswith('R$')]
    if len(salary)!=1 or abs(salary[0]['bbox'][0]-names[-1]['bbox'][0])>=12:
        raise ValueError('The selected salary lies outside its named column')
    return value


def prove(employer, organizer, opening, issuer, published):
    """Match individual act identity and both operative row states across two renditions."""
    for parts in (employer,organizer):
        _structure(parts)
    ids = [_identity(parts,opening,issuer,published) for parts in (employer,organizer)]
    if ids[0]!=ids[1] or any(_text(employer[key]['text']).casefold()!=_text(organizer[key]['text']).casefold()
                            for key in ('heading','previous_marker','replacement_marker','continuation_header')):
        raise ValueError('The employer and organizer selections do not match the same individual act and table')
    rows = {}
    for state in ('previous','replacement'):
        header,row = (organizer[f'{state}_{field}'] for field in ('header','row'))
        value = native_row(header,row)
        scanned_header,scanned_row = (employer[f'{state}_{field}'] for field in ('header','row'))
        expected = _text(scanned_row['text']).split(' | ')
        if (normalized(scanned_header['text'])!=_HEADER or scanned_header['page']!=scanned_row['page']
                or len(expected)!=2 or _values(*expected)!=value):
            raise ValueError('The reviewed employer row differs from the native organizer row')
        rows[state] = value
    if any(rows['previous'][key]!=rows['replacement'][key] for key in ('title','workplace')):
        raise ValueError('The before-and-after selections do not identify the same printed role and workplace')
    return {'identity':ids[0],**rows}
