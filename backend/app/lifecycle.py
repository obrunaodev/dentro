"""Derive contest phases from dated official evidence without guessing missing milestones."""
import re
import os
import unicodedata
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from .evidence_text import opening_document
from .notice_details import canonical_notice_id, governed_notice_ids, notice_identifier

BRAZIL = ZoneInfo('America/Sao_Paulo')
STAGES = ('authorized', 'published', 'registration_open', 'registration_closed', 'finalized')
MONTHS = ('janeiro', 'fevereiro', 'marco', 'abril', 'maio', 'junho', 'julho',
          'agosto', 'setembro', 'outubro', 'novembro', 'dezembro')
DATE_PATTERN = re.compile(r'\b(?:(\d{1,2})[/\.](\d{1,2})[/\.](\d{4})|'
                          r'(\d{1,2})\s*(?:\([a-z\s-]{1,40}\)\s*)?de\s+('
                          + '|'.join(MONTHS) + r')\s+(?:de\s+)?(\d{4}))\b')
HOUR_PATTERN = re.compile(r'\b(\d{1,2})(?:\s*\([^)]{1,25}\))?\s*(?:h(?:oras?)?|:)'
                          r'\s*(\d{2})?(?:min(?:utos?)?)?\b')


def _normalized(text):
    letters = ''.join(char for char in unicodedata.normalize('NFKD', text.casefold())
                      if not unicodedata.combining(char))
    return ' '.join(letters.split())


def _clock(now):
    if now is None:
        return datetime.now(BRAZIL)
    if isinstance(now, datetime):
        return now.replace(tzinfo=BRAZIL) if now.tzinfo is None else now.astimezone(BRAZIL)
    if isinstance(now, date):
        return datetime.combine(now, time.min, BRAZIL)
    raise ValueError('Invalid lifecycle clock')


def _date_matches(text):
    matches = []
    for match in DATE_PATTERN.finditer(text):
        day, month, year, named_day, named_month, named_year = match.groups()
        try:
            value = date(int(year or named_year), int(month) if month else MONTHS.index(named_month) + 1,
                         int(day or named_day))
        except ValueError:
            continue
        matches.append((value, match.start(), match.end()))
    return matches


def _dated_instant(text, matches, index, closing):
    value, start, end = matches[index]
    before_start = matches[index - 1][2] if index else 0
    before = text[max(before_start, start - 85):start]
    after_end = matches[index + 1][1] if index + 1 < len(matches) else len(text)
    after = text[end:min(after_end, end + 55)]
    preceding = list(HOUR_PATTERN.finditer(before))
    following = HOUR_PATTERN.search(after) if re.match(r'^\s*,?\s*(?:ate\s+)?(?:as|a partir das|das)\b', after) else None
    final_day_hours = list(HOUR_PATTERN.finditer(text[:matches[0][1]])) if re.search(
        r'ultimo dia', text[:matches[0][1]]) else []
    if final_day_hours:
        hour = final_day_hours[-1] if closing else None
    else:
        hour = preceding[-1] if preceding else following
    if hour and int(hour[1]) < 24 and int(hour[2] or '0') < 60:
        at = time(int(hour[1]), int(hour[2] or '0'))
        precision = 'minute'
    else:
        at, precision = (time(23, 59, 59), 'day') if closing else (time.min, 'day')
    return datetime.combine(value, at, BRAZIL).isoformat(), precision


def _registration_events(passage):
    text = _normalized(passage['passage'])
    registration = re.search(r'\b(?:inscri(?:cao|coes)|inscrever)\b', text)
    if registration is None:
        return []
    dates = [(value, start, end) for value, start, end in _date_matches(text)
             if start > registration.start() and not re.search(
                 r'\b(?:lei|decreto|resolucao|portaria)\b[^.;]{0,85}\bde\s*$', text[max(0, start - 100):start])]
    if not dates:
        return []
    prefix = text[:dates[0][1]]
    if re.search(r'\b(?:isencao|pagamento|taxa|cartao|recurso|deferidas|indeferidas|restituicao|'
                 r'devolucao|laudo|resultado|imprimir|homologacao|requerimento|tempo adicional|'
                 r'atendimento especial|minhas inscricoes)\b|posterior ao encerramento', prefix):
        return []
    range_word = re.search(r'\b(?:periodo|das|entre|realizarao|realizacao|efetuadas|abertas|inscrever)\b', prefix)
    connector = re.search(r'\b(?:a|as|ate|e)\b', text[dates[0][2]:dates[1][1]]) if len(dates) >= 2 else None
    if len(dates) >= 2 and (range_word or connector) and dates[0][0] <= dates[1][0]:
        return [('registration_opening', *_dated_instant(text, dates, 0, False)),
                ('registration_deadline', *_dated_instant(text, dates, 1, True))]
    if re.search(r'\b(?:ate|termino|encerramento|fim)\b', prefix):
        return [('registration_deadline', *_dated_instant(text, dates, 0, True))]
    if re.search(r'\b(?:inicio|abertura|a partir)\b', prefix):
        return [('registration_opening', *_dated_instant(text, dates, 0, False))]
    return []


def _document_sections(document):
    pages = document.get('pages', [])
    if not isinstance(pages, list):
        raise ValueError('Invalid lifecycle document pages')
    if not pages:
        for citation in document.get('evidence', []):
            if not isinstance(citation, dict) or not isinstance(citation.get('passage'), str):
                raise ValueError('Invalid lifecycle citation')
            yield {'source_url': document['url'], 'page': citation.get('page'), 'passage': citation['passage']}
        return
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get('text'), str):
            raise ValueError('Invalid lifecycle page text')
        sections = re.split(r'(?m)(?=^\s*\d+\.\d+(?:\.\d+)*\.)', page['text'])
        for section in sections:
            if section.strip():
                yield {'source_url': document['url'], 'page': page.get('page'), 'passage': section.strip()}


def original_registration_opening(document):
    """Return an unambiguous registration start from the original opening notice."""
    if not isinstance(document, dict):
        raise ValueError('Invalid original notice')
    if document.get('kind') == 'amendment' or not opening_document(document, _normalized):
        return None
    entries = [{**section, 'value': value, 'precision': precision}
               for section in _document_sections(document)
               for name, value, precision in _registration_events(section) if name == 'registration_opening']
    return entries[0] if len({entry['value'][:10] for entry in entries}) == 1 else None


def _same_contest(document, selected):
    if document['url'] == selected['url']:
        return True
    expected = canonical_notice_id(notice_identifier(selected))
    if expected is None:
        return False
    header = '\n'.join(page['text'] for page in document.get('pages', [])[:2])
    actual = canonical_notice_id(notice_identifier(document))
    governed = governed_notice_ids(document)
    if governed:
        return governed == {expected}
    if actual is not None:
        return actual == expected
    references = re.findall(r'\b(?:edital|concurso(?: publico)?)\s*(?:n[.oº° ]*)?(\d+)\s*/\s*((?:19|20)\d{2})\b',
                            _normalized(header)[:7000])
    return {canonical_notice_id('/'.join(value)) for value in references} == {expected}


def _completed_milestones(document, sections):
    if opening_document(document, _normalized):
        return {'finalization': [], 'exam_completion': []}
    header = _normalized('\n'.join(p['passage'] for p in sections[:2]))[:5000]
    if re.search(r'\b(?:sem efeito|anula|anulado|revoga|revogado|cancelamento|cancelad[oa]|suspens[oa])\b', header):
        return {'finalization': [], 'exam_completion': []}
    if re.search(r'\bnao\s+(?:(?:foi|foram|sera|fica)\s+)?(?:homologa|homologo|homologou|torna public|divulga|realiza)', header):
        return {'finalization': [], 'exam_completion': []}
    # An opening edital describes future homologation; only an operative later act establishes completion.
    result_act = bool(re.search(r'\b(?:homologa|homologo|homologou|homologar|homologado|torna public[oa]|divulga)\b', header))
    future = bool(re.search(r'\b(?:sera|serao|prevista|previsto|a ser)\b.{0,100}\b(?:homologa|resultado final)', header))
    final = result_act and not future and bool(re.search(
        r'\b(?:homolog(?:a(?:r|do|cao)?|o)\b.{0,140}\bresultado final\b.{0,100}\bconcurso(?: publico)?\b|'
        r'homologa(?:r|do)?\b.{0,100}\bconcurso publico\b|'
        r'(?:torna public[oa]|divulga)\b.{0,90}\bhomologacao (?:do|deste) concurso publico\b|'
        r'resultado final e homologacao (?:do|deste) concurso)\b', header))
    passive = re.search(r'\bresultado final no concurso publico\b[^.;]{0,450}\bfica\s+(?:devidamente\s+)?homologado\b', header)
    past = re.search(r'\bhomologou\s+(?:os?\s+)?resultados?\s+fina(?:l|is)\b[^.;]{0,250}\b(?:concurso|certames?)\b', header)
    final = final or bool(result_act and not future and (passive or past))
    substage = bool(re.search(r'\b(?:homologacao|resultado final)\s+(?:das?|dos?)\s+(?:inscricoes|isencoes|'
                             r'provas?|avaliac(?:ao|oes)|heteroidentificacao|pericia|titulos)\b', header))
    exam = result_act and bool(re.search(r'\b(?:resultado (?:final|definitivo|preliminar) (?:das?|nas?) provas? '
                                        r'(?:objetivas?|discursivas?)|gabaritos? (?:oficiais? )?(?:definitivos?|preliminares?))\b', header))
    exam = exam or bool(re.search(r'\bprovas? (?:objetivas?|discursivas?) (?:foi|foram) realizadas?\b', header))
    return {'finalization': sections[:1] if final and not substage else [],
            'exam_completion': sections[:1] if exam else []}


def _exam_schedule(passage):
    lines = [_normalized(line) for line in passage['passage'].splitlines() if line.strip()]
    activities = r'^(?:publicacao|divulgacao|prazo|disponibilizacao|periodo|recurso)\b'
    exam = r'\b(?:aplicacao|realizacao)\s+(?:das?|de)\s+provas?\s+(?:objetivas?|discursivas?)\b'
    excluded = r'\b(?:nao|adiamento|adiadas?|canceladas?|suspensas?|reagendamento)\b'
    scheduled = set()
    for index in range(len(lines)):
        row = ''
        for following in range(index, min(index + 3, len(lines))):
            if following > index and re.search(activities, lines[following]):
                break
            row = ' '.join((row, lines[following])).strip()
            match = re.search(exam, row)
            if match is None:
                continue
            if re.search(excluded, row):
                break
            dates = _date_matches(row[match.end():])
            if dates:
                scheduled.update(value.isoformat() for value, _, _ in dates)
                break
    text = ' '.join(lines)
    # Narrative dates must follow their scheduling clause, not a later publication or legal reference.
    unrelated = (r'\b(?:nao|gabaritos?|resultado|cartao|consulta|divulgacao|publicacao|divulgad[oa]s?|'
                 r'publicad[oa]s?|informad[oa]s?|lei|decreto|adiadas?|suspensas?|canceladas?)\b')
    verbal = (r'\bprovas?\b(?:(?![.;]|' + unrelated + r').){0,180}?'
              r'\bsera\s*o?\s+(?:realizadas?|aplicadas?)\b'
              r'(?:(?![;]|' + unrelated + r').){0,160}?'
              r'\b(?:no dia|na data (?:provavel )?de)\s*')
    explicit_date = (r'\b(?:aplicacao|realizacao) das provas\s+tem data '
                     r'(?:inicialmente )?prevista para o dia\s*')
    for match in re.finditer(verbal + '|' + explicit_date, text):
        dates = _date_matches(text[match.end():match.end() + 55])
        if dates and dates[0][1] == 0:
            scheduled.add(dates[0][0].isoformat())
    table = re.search(r'\bdata, duracao, turno de realizacao das provas\b', text)
    if table:
        # Stop at the next edital subsection or publication activity, before unrelated dates can enter.
        rows = re.split(r'\b\d+\.\d+\.?\s|\b(?:publicacao|divulgacao|gabaritos?|resultado)\b',
                        text[table.end():table.end() + 700], maxsplit=1)[0]
        if not re.search(excluded, rows):
            scheduled.update(value.isoformat() for value, _, _ in _date_matches(rows))
    return sorted(scheduled)


def _unique_event(events, name):
    candidates = {entry['value'] for entry in events[name]}
    if len(candidates) == 1:
        return next(iter(candidates))
    precise = {entry['value'] for entry in events[name] if entry.get('precision') == 'minute'}
    if len({value[:10] for value in candidates}) == 1 and len(precise) == 1:
        return next(iter(precise))
    return None


def _schedule_interruption(document, sections):
    if opening_document(document, _normalized):
        return []
    for section in sections[:3]:
        header = _normalized(section['passage'])[:1500]
        if re.search(r'\b(?:na hipotese|caso|podera|se houver)\b', header):
            continue
        action = r'\b(?:(?:fica|foi|foram|torna public[oa])\s+(?:o |a |as |os )?(?:suspens[oa]s?|cancelad[oa]s?|anulad[oa]s?|adiad[oa]s?|cancelamento|suspensao|adiamento)|suspende|cancela|anula|revoga|adia)\b'
        if re.search(action + r'.{0,130}\b(?:concurso|provas?|cronograma|inscricoes)\b', header):
            return [section]
    return []


def lifecycle_for_observation(observation, selected_document, status, registration_deadline=None, now=None):
    """Read lifecycle evidence only from the selected notice and documents with matching literal contest identity."""
    if not isinstance(observation, dict) or not isinstance(selected_document, dict) or status not in ('authorized', 'published', 'closed'):
        raise ValueError('Invalid contest lifecycle input')
    evidence = {name: [] for name in ('registration_opening', 'registration_deadline', 'exam_schedule', 'exam_completion', 'finalization')}
    interruptions = []
    documents = {document['url']: document for document in [selected_document, *observation.get('documents', [])]
                 if isinstance(document, dict) and isinstance(document.get('url'), str)
                 and document.get('relationship') not in ('unassociated', 'similar')
                 and (document['url'] == selected_document['url'] or document.get('media_type') == 'application/pdf'
                      or document.get('kind') == 'gazette_act' and document.get('act_isolated') is True)}
    for document in documents.values():
        if (os.environ.get('DENTRO_PROGRESSIVE_PUBLICATION') == '1' and document.get('archive_key')
                and document.get('media_type') == 'application/pdf' and not document.get('act_isolated')):
            from .document_quality import validated_publication_evidence
            document = validated_publication_evidence(document)
            if document is None:
                continue
        if not _same_contest(document, selected_document):
            continue
        sections = list(_document_sections(document))
        for section in sections:
            for name, value, precision in _registration_events(section):
                evidence[name].append({**section, 'value': value, 'precision': precision})
            for exam_date in _exam_schedule(section):
                evidence['exam_schedule'].append({**section, 'value': exam_date, 'precision': 'day'})
        milestones = _completed_milestones(document, sections)
        for name, passages in milestones.items():
            evidence[name].extend(passages)
        interruptions.extend(_schedule_interruption(document, sections))
    facts = {'registration_opens_at': _unique_event(evidence, 'registration_opening'),
             'registration_closes_at': _unique_event(evidence, 'registration_deadline'),
             'exam_date': _unique_event(evidence, 'exam_schedule'),
             'exam_dates': sorted({entry['value'] for entry in evidence['exam_schedule']}),
             'exam_completion_confirmed': bool(evidence['exam_completion']),
             'finalization_confirmed': bool(evidence['finalization']), 'evidence': evidence,
             'schedule_interrupted': bool(interruptions), 'interruption_evidence': interruptions[:4],
             'cancellation_confirmed': any(re.search(
                 r'\b(?:cancela|anula|revoga)\s+(?:o concurso(?: publico)?|a autorizacao)\b|'
                 r'\b(?:fica|foi)\s+(?:cancelado|anulado|revogado)\s+o concurso\b',
                 _normalized(section['passage'])) for section in interruptions)}
    facts['conflicts'] = [name for name in ('registration_opening', 'registration_deadline', 'exam_schedule')
                          if evidence[name] and _unique_event(evidence, name) is None]
    facts['evidence'] = {name: list({(item['source_url'], item.get('page'), item['passage']): item
                                   for item in entries}.values())[:4] for name, entries in evidence.items()}
    return refresh_lifecycle({'status': status, 'registration_deadline': registration_deadline, 'lifecycle': facts}, now)


def _registration_stage(status, opens, closes, clock):
    if closes and clock > closes:
        return 'registration_closed', 'official_registration_deadline'
    if opens and closes and opens <= clock <= closes:
        return 'registration_open', 'official_registration_dates'
    if status == 'closed' and closes is None:
        return 'registration_closed', 'reviewed_status'
    return 'published', 'official_opening_notice'


def refresh_lifecycle(item, now=None):
    """Refresh time-dependent public phases while keeping legacy statuses and recorded evidence unchanged."""
    if not isinstance(item, dict) or item.get('status') not in ('authorized', 'published', 'closed'):
        raise ValueError('Invalid persisted contest lifecycle')
    if isinstance(item.get('lifecycle'), dict) and item['lifecycle'].get('ingestion_version') == 2:
        from .ingestion_publication import refresh_projected_lifecycle
        return refresh_projected_lifecycle(item, now)
    facts = item.get('lifecycle')
    if facts is None:
        facts = {}
    if not isinstance(facts, dict):
        raise ValueError('Invalid lifecycle facts')
    clock = _clock(now)
    opens_value, closes_value = facts.get('registration_opens_at'), facts.get('registration_closes_at')
    conflicts = facts.get('conflicts', [])
    if closes_value is None and item.get('registration_deadline') and 'registration_deadline' not in conflicts:
        closes_value = datetime.combine(date.fromisoformat(item['registration_deadline']), time(23, 59, 59), BRAZIL).isoformat()
    opens = datetime.fromisoformat(opens_value).astimezone(BRAZIL) if opens_value else None
    closes = datetime.fromisoformat(closes_value).astimezone(BRAZIL) if closes_value else None
    stage, basis = _registration_stage(item['status'], opens, closes, clock)
    if item['status'] == 'authorized':
        stage, basis = 'authorized', 'official_authorization'
    if facts.get('schedule_interrupted') or 'registration_deadline' in conflicts:
        stage, basis = 'published', 'official_opening_notice'
    exam_dates = facts.get('exam_dates', [])
    if not isinstance(exam_dates, list) or any(not isinstance(value, str) for value in exam_dates):
        raise ValueError('Invalid persisted exam dates')
    exam_dates = set(exam_dates)
    if facts.get('exam_date') is not None:
        exam_dates.add(facts['exam_date'])
    if exam_dates and all(date.fromisoformat(value) < clock.date() for value in exam_dates):
        stage, basis = 'registration_closed', 'elapsed_exam_date'
    if facts.get('registration_closed_confirmed'):
        stage, basis = 'registration_closed', 'official_registration_status'
    if facts.get('exam_completion_confirmed'):
        stage, basis = 'registration_closed', 'official_exam_completion'
    if facts.get('finalization_confirmed'):
        stage, basis = 'finalized', 'official_final_homologation'
    return {**facts, 'stage': stage, 'basis': basis, 'as_of': clock.date().isoformat(),
            'registration_opens_at': opens_value, 'registration_closes_at': closes_value,
            'registration_not_started': bool(opens and clock < opens),
            'exam_date': facts.get('exam_date'),
            'exam_dates': sorted(exam_dates),
            'evidence': facts.get('evidence', {name: [] for name in ('registration_opening', 'registration_deadline',
                                                                   'exam_schedule', 'exam_completion', 'finalization')}),
            'exam_completion_unconfirmed': False,
            'unknown_fields': [name for name, value in (('registration_opening', opens_value),
                                                       ('registration_deadline', closes_value))
                               if value is None and stage != 'authorized']}


def profile_analysis_allowed(item, now=None):
    """Limit following and private profile analysis to opportunities still worth entering."""
    lifecycle = refresh_lifecycle(item, now)
    if lifecycle.get('ingestion_version') == 2:
        return lifecycle['decision']['inclusion'] == 'active'
    return lifecycle['stage'] in ('authorized', 'published', 'registration_open')
