"""Read a bounded registration announcement and its explicitly declared same-act employer alias."""
import re

from collectors.banks import normalized

REGISTRATION = r'torna publico que serao recebidas inscricoes ao concurso publico\b'
OPENING = r'torna publica\s+a\s+realizacao\s+de\s+concurso publico\b'
OPERATIVE = '(?:' + REGISTRATION + '|' + OPENING + ')'
OFFICE = r'(?:diretor|diretora|reitor|reitora|presidente|prefeito|prefeita|secretario|secretaria)(?:-geral)?'
SUBJECT = (r'\b(?:o|a)\s+' + OFFICE + r'\s+(?:do|da)\s+'
           r'(?P<name>[^(),;:.]{2,300}?)\s*\((?P<alias>[^()]{1,100})\)\s*,'
           r'(?P<body>.{0,1800}?)\b' + REGISTRATION)


def registration_issuer(text, expected, folded, positions):
    """Require a unique native subject, approved literal alias and finite legal qualifiers."""
    if (not isinstance(text, str) or not isinstance(expected, str) or not expected.strip()
            or not isinstance(folded, str) or len(folded) > 24000 or not isinstance(positions, list)
            or len(positions) != len(folded) or any(type(value) is not int or not 0 <= value < len(text) for value in positions)):
        raise ValueError('Invalid bounded native registration statement')
    matches = list(re.finditer(SUBJECT, folded))
    first = re.search(OPERATIVE, folded)
    if len(matches) != 1 or first is None or matches[0].end() != first.end():
        return None
    match = matches[0]
    if (normalized(expected) not in (match['name'].strip(), match['alias'].strip())
            or not _qualified_registration(match['body']) or not _own_statement(text, positions[match.start()])):
        return None
    if re.match(r'(?:instituto|instituicao|centro|universidade|tribunal|ministerio|prefeitura|fundacao|secretaria|conselho|assembleia|camara|defensoria|procuradoria|autarquia)\b', match['name'].strip()) is None:
        return None
    if re.search(r'\b(?:que|torna|esclarece|informa|comunica|declara|representado|representada|representante|segundo|conforme|retifica|homologa)\b', match['name']):
        return None
    passage = text[positions[match.start()]:positions[match.end() - 1] + 1]
    name = ' '.join(text[positions[match.start('name')]:positions[match.end('name') - 1] + 1].split())
    alias = ' '.join(text[positions[match.start('alias')]:positions[match.end('alias') - 1] + 1].split())
    return {'passage': passage, 'operative_name': name,
            'same_act_alias': {'full_name': name, 'alias': alias, 'passage': passage}}


def _qualified_registration(body):
    body = body.strip(' ,')
    person, separator, following = body.partition(',')
    if re.fullmatch(r'(?:professor|professora|doutor|doutora) [a-z]+(?: [a-z]+){1,7}', person):
        if re.search(r'\b(?:instituicao|banco|empresa|ministerio|tribunal|prefeitura|outro|outra|representante|esclarece|informa|comunica|torna)\b', person):
            return False
        body = following.strip() if separator else ''
    number = r'\d[\d.]*/(?:\d{4}|\d{2})'
    numbers = r'n[.oº° ]*' + number + r'(?:\s*(?:,\s*| e\s+)' + number + r')*'
    citation = r'(?:(?:das leis|dos decretos)|da instrucao normativa [a-z]{2,12})\s+' + numbers
    return re.fullmatch(r'no uso de suas atribuicoes legais e considerando os termos\s+'
                        + citation + r'(?:,\s*' + citation + r'){0,5}', body) is not None


def _own_statement(text, start):
    # A quoted or introduced act is evidence about another publication, not the
    # current act's own employing declaration even when the exact alias appears.
    prefix = text[:start]
    if len(prefix) > 2000 or any(character.isalpha() and character.islower() for character in prefix):
        return False
    if prefix.rsplit('\n', 1)[-1].strip():
        return False
    lines = [line.strip() for line in prefix.splitlines() if line.strip()]
    if any(':' in line for line in lines) or lines and re.fullmatch(r'[\'"‘’“”«»>]+', lines[-1]):
        return False
    return re.search(r'\b(?:segundo|conforme|transcreve|reproduz|reproducao|cita|citado|citada|citacao|seguinte)\b', normalized(prefix[-500:])) is None
