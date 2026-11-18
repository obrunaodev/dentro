"""Check the complete statements of narrowly scoped faculty amendments."""
import re


_DATE = r'\d{1,2} de [a-z]+ de 20\d{2}'
_NOTICE = r'edital n[º°o.]?\s*\d+/20\d{2}'
_REVISION = r'\d+[ªa] retificacao'
_ITEM = r'\d+(?:\.\d+)+'
_CODES = r'\d+(?:, \d+)* e \d+'
_DAY = r'\d{2}/\d{2}/20\d{2}'
_TIME = r'\d{1,2}h\d{2}'

_FEE_PAYMENT = re.compile(
    r'fica assegurado as pessoas candidatas que tiverem seus pedidos de isencao da taxa de inscricao '
    rf'indeferidos no resultado final o prazo excepcional ate {_DATE} para efetuar o pagamento da respectiva taxa, '
    r'por meio do sistema eletronico oficial do concurso, a fim de assegurar a antecedencia prevista no subitem '
    rf'{_ITEM} e em carater excepcional ao prazo estabelecido no subitem {_ITEM} deste edital, '
    r'sem reabertura geral das inscricoes\.'
)
_APPEAL_PERIOD = re.compile(
    r'em razao da inclusao da metodologia de equidade de genero no preenchimento das vagas reservadas '
    r'as pessoas negras [–-] pn, fica reaberto o prazo para apresentacao de impugnacao parcial ou total '
    rf'do {_NOTICE}, por \d+ \([a-z ]+\) dias uteis, contados do primeiro dia util subsequente a publicacao '
    rf'desta {_REVISION}, observados os procedimentos previstos no item {_ITEM} do edital, '
    r'sem alteracao dos prazos de inscricao e de isencao ja estabelecidos\.'
)
_APPEAL_RULES = re.compile(
    r'para fins de aplicacao do prazo de impugnacao reaberto no inciso [ivxl]+, ficam ratificadas as disposicoes '
    rf'dos subitens (?P<effect>{_ITEM}) e (?P<window>{_ITEM}) do {_NOTICE}, nos seguintes termos: '
    r'(?P=effect)\. a apresentacao de impugnacao nao suspende automaticamente o prazo de inscricao, a execucao '
    r'do concurso ou a pratica dos demais atos previstos neste edital, salvo decisao expressa da comissao do '
    r'concurso ou da autoridade competente\. (?P=window)\. caso a retificacao decorrente do acolhimento de '
    r'impugnacao altere substancialmente as condicoes de participacao no concurso, a comissao do concurso '
    r'avaliara a necessidade de reabertura ou prorrogacao de prazo, observada a legislacao aplicavel e a '
    r'preservacao da isonomia entre as pessoas interessadas\.'
)
_PROFILE_ADD = re.compile(
    rf'no anexo i [–-] quadro geral de vagas, fica acrescentada, para os codigos {_CODES}, a indicacao dos '
    rf'respectivos perfis complementares de atuacao, de carater descritivo, na forma do anexo c desta {_REVISION}\. '
    r'para clareza e consolidacao da informacao, o anexo c reproduz os requisitos de formacao academica e '
    rf'habilitacao minima vigentes, observada, para o codigo \d+, a redacao estabelecida pela {_REVISION}\. '
    r'os perfis complementares nao constituem exigencia autonoma de habilitacao, nao restringem o rol de '
    r'graduacoes ou pos-graduacoes admitidas e nao alteram os conteudos programaticos ou o nivel de ingresso de '
    r'cada codigo\.'
)
_PROFILE_REMOVE = re.compile(
    rf'fica tornado sem efeito, por erro material, o inciso [ivxl]+ da {_REVISION} do {_NOTICE}, publicada em '
    rf'{_DATE}, que previu a inclusao de perfis complementares de atuacao para os codigos {_CODES} e sua '
    r'apresentacao no anexo c\. ficam excluidas as referencias ao anexo c e aos referidos perfis complementares '
    r'de atuacao, sem alteracao dos requisitos de formacao e habilitacao, dos conteudos programaticos, dos niveis '
    r'de ingresso ou do quantitativo e da distribuicao das vagas vigentes\.'
)
_UNCHANGED_QUOTAS = re.compile(
    rf'permanecem inalterados os quantitativos e a distribuicao das \d+ \([a-z ]+\) vagas do anexo i [–-] '
    rf'quadro geral de vagas, nos codigos {_CODES}, incluindo \d+ \([a-z ]+\) vaga pcd, \d+ \([a-z ]+\) '
    r'vagas pn e \d+ \([a-z ]+\) vagas de ampla concorrencia; os requisitos de formacao academica e habilitacao '
    rf'minima vigentes, inclusive a alteracao do codigo \d+ efetuada pela {_REVISION}; o anexo ii [–-] conteudo '
    r'programatico e temas das provas; o item \d+ do anexo iii [–-] metodologia de distribuicao das reservas '
    rf'de vagas; e as demais disposicoes do {_NOTICE} e de sua {_REVISION} que nao tenham sido expressamente '
    rf'alteradas por este ato, inclusive o periodo de inscricoes das {_TIME} de {_DAY} as {_TIME} de {_DAY}, o '
    rf'periodo de isencao das {_TIME} de {_DAY} as {_TIME} de {_DAY} e a prova de conhecimentos em {_DAY}, no '
    r'turno (?:matutino|vespertino|noturno), ressalvada a reabertura do prazo de impugnacao prevista no '
    r'inciso [ivxl]+ desta retificacao\.'
)
_SIGNATURE = re.compile(
    rf' reitoria da (?P<university>universidade [a-z ]{{4,130}} [–-] [a-z]+), em [a-z ]+/[a-z]{{2}}, '
    rf'aos? {_DATE}\. [a-z ]{{3,100}} reitor da (?P=university)'
)
_ATTACHMENT = re.compile(rf' anexo ([a-z]) a ({_REVISION} do {_NOTICE}) ')
_METHOD_START = re.compile(
    r'inclusao do item (?P<item>\d+) no anexo iii (?P=item)\. metodologia de equidade de genero nas vagas '
    r'reservadas as pessoas negras (?P=item)\.1\.'
)
_METHOD_END = re.compile(
    rf'\d+\.4\.4\. o anexo b desta {_REVISION} apresenta simulacao com nomes, notas e classificacoes ficticios, '
    rf'considerando as vagas pn fixas dos codigos {_CODES}\. o exemplo nao representa pessoas inscritas ou '
    r'resultados efetivos do concurso\.$'
)
_EXAMPLE_START = 'exemplo ilustrativo [–-] equidade de genero nas vagas pn 1. finalidade e premissas'
_EXAMPLE_END = re.compile(
    r'8\. limites do exemplo a simulacao nao corresponde a pessoas inscritas ou resultados reais\. a selecao '
    rf'efetiva observara as listas pn definitivas dos codigos {_CODES}, os resultados da concorrencia '
    r'concomitante, a legislacao aplicavel e os demais criterios do edital\.$'
)
_EXAMPLE_HEADINGS = (
    'finalidade e premissas', 'vagas consideradas na simulacao', 'passo 1 – classificacao inicial por merito',
    'passos 2 e 3 – composicao inicial e diferenca', 'passo 4 – alternativas para maior equilibrio',
    'passo 5 – calculo do afastamento', 'resultado da aplicacao da metodologia', 'limites do exemplo',
)
_METHOD_COUNTS = (
    ('', 0), ('.1', 1), ('.2', 1), ('.2.1', 2), ('.2.2', 1), ('.2.3', 1), ('.3', 0),
    ('.3.1', 2), ('.3.2', 2), ('.3.3', 3), ('.3.4', 2), ('.3.5', 3), ('.3.6', 2),
    ('.3.7', 1), ('.3.8', 2), ('.3.9', 3), ('.3.10', 1), ('.3.11', 1), ('.4', 0),
    ('.4.1', 2), ('.4.2', 2), ('.4.3', 1), ('.4.4', 2),
)
_PROBATION = re.compile(
    r'durante o periodo de estagio probatorio, nao serao autorizados, em regra, pedidos de cessao, remocao ou '
    r'transferencia formulados por iniciativa do servidor, devendo este permanecer em exercicio na lotacao para '
    r'a qual foi nomeado, ressalvadas as hipoteses previstas na legislacao vigente e as situacoes excepcionais '
    r'devidamente justificadas e autorizadas pela autoridade competente, observado o interesse publico\.'
)
_RESERVE_PARAGRAPHS = tuple(map(re.compile, (
    rf'em observancia ao § \d+º do art\. \d+º da lei estadual n[º°o.]?\s*\d+(?:\.\d+)*, de {_DATE}, '
    r'a [a-z]+ observara a equidade de genero no preenchimento das vagas reservadas as pessoas negras [–-] pn, '
    r'buscando uma composicao equilibrada entre as pessoas selecionadas para essa modalidade\.',
    r'a equidade de genero sera aplicada exclusivamente as vagas pn, respeitados os codigos de vaga, os '
    r'quantitativos, os niveis de ingresso e os requisitos de habilitacao estabelecidos no anexo i deste edital\.',
    r'o preenchimento das vagas pn observara duas etapas: i [–-] classificacao por merito, em ordem decrescente '
    r'da nota final dentro de cada codigo, conforme os criterios de desempate do edital; ii [–-] verificacao da '
    r'composicao de genero das pessoas inicialmente selecionadas e, quando viavel, aplicacao do equilibrio de '
    r'genero com menor afastamento da classificacao, conforme o item \d+ do anexo iii\.',
    r'inicialmente, sera identificada a pessoa pn mais bem classificada para cada vaga reservada\. em seguida, '
    r'sera verificado se existem outras composicoes possiveis entre as pessoas aprovadas e habilitadas nos '
    r'respectivos codigos que apresentem maior equilibrio de genero\.',
    r'entre as composicoes que apresentarem o mesmo maior equilibrio de genero viavel, sera selecionada aquela '
    r'que exigir o menor afastamento das posicoes classificatorias, segundo os calculos objetivos previstos '
    r'no item \d+ do anexo iii\.',
    r'para os codigos com uma vaga pn, o afastamento individual correspondera a posicao da pessoa selecionada '
    r'na lista pn, subtraida de uma unidade\. o afastamento total correspondera a soma dos afastamentos '
    r'individuais, aplicados os criterios de desempate previstos no item \d+ do anexo iii\.',
    r'a aplicacao da equidade podera modificar a prioridade de preenchimento da vaga pn entre pessoas aprovadas '
    r'no mesmo codigo, exclusivamente nas hipoteses e conforme os criterios definidos no item \d+ do anexo iii, '
    r'sem alteracao das notas finais, das posicoes originais nas listas ou da alocacao das vagas entre os codigos\.',
    r'se nao houver composicao mais equilibrada viavel entre as pessoas pn aprovadas e habilitadas nos codigos '
    r'contemplados, sera preservada a selecao decorrente do merito, nao permanecendo vaga ociosa exclusivamente '
    r'pela impossibilidade de alcancar o equilibrio pretendido\.',
    r'a composicao resultante e os calculos aplicados serao divulgados em demonstrativo fundamentado, assegurada '
    rf'a possibilidade de recurso administrativo\. o exemplo constante do anexo b desta {_REVISION} destina-se '
    r'exclusivamente a facilitar a compreensao do procedimento\.',
)))


def ancillary_statement(text):
    """Accept payment and appeal procedure or an explicitly non-operative profile change."""
    return any(statement.fullmatch(text) for statement in
               (_FEE_PAYMENT, _APPEAL_PERIOD, _APPEAL_RULES, _PROFILE_ADD, _PROFILE_REMOVE))


def added_procedure(pointers, text):
    """Bind procedural additions to the declared one subitem or contiguous reserve subitems."""
    if len(pointers) == 1:
        match = re.fullmatch(rf'{re.escape(pointers[0])}\. (.+)', text)
        return bool(match and _PROBATION.fullmatch(match[1]))
    start, end = (pointer.rsplit('.', 1) for pointer in pointers)
    count = int(end[1]) - int(start[1]) + 1
    if start[0] != end[0] or count != len(_RESERVE_PARAGRAPHS):
        return False
    numbers = [f'{start[0]}.{i}' for i in range(int(start[1]), int(end[1]) + 1)]
    labels = '|'.join(map(re.escape, numbers))
    blocks = re.split(rf'(?<!\S)({labels})\. ', text)
    return (not blocks[0] and blocks[1::2] == numbers
            and all(rule.fullmatch(block.strip()) for rule, block in zip(_RESERVE_PARAGRAPHS, blocks[2::2])))


def closing_statement(text, simple_statement):
    """Validate the conclusion, including the publisher signature and any declared appendices."""
    signature = _SIGNATURE.search(text)
    main = text[:signature.start()] if signature else text
    if simple_statement.fullmatch(main):
        return signature is None or signature.end() == len(text)
    return bool(signature and _UNCHANGED_QUOTAS.fullmatch(main) and _reserve_appendices(text[signature.end():]))


def _reserve_appendices(text):
    intro, *parts = _ATTACHMENT.split(text)
    if intro or len(parts) != 6:
        return False
    first, first_notice, method, second, second_notice, example = parts
    if first != 'a' or second != 'b' or first_notice != second_notice:
        return False
    start = _METHOD_START.match(method)
    if not start or not _METHOD_END.search(method) or not re.match(_EXAMPLE_START, example) or not _EXAMPLE_END.search(example):
        return False
    item = start['item']
    _, *method_parts = re.split(rf'(?<!\S)({item}(?:\.\d+)*)\. (?=[a-z])', method)
    if method_parts[::2] != [item + suffix for suffix, _ in _METHOD_COUNTS]:
        return False
    method_shapes = [(count, int(suffix == '.3.10'), 0) for suffix, count in _METHOD_COUNTS]
    labels = [f'{index}. {heading}' for index, heading in enumerate(_EXAMPLE_HEADINGS, 1)]
    _, *example_parts = re.split(rf'(?<!\S)({"|".join(map(re.escape, labels))})(?!\w)', example)
    example_shapes = [(2, 0, 0), (0, 0, 0), (2, 1, 0), (2, 0, 0), (2, 0, 1), (4, 0, 1), (2, 0, 0), (2, 0, 0)]
    return (example_parts[::2] == labels and [_sentence_shape(part) for part in method_parts[1::2]] == method_shapes
            and [_sentence_shape(part) for part in example_parts[1::2]] == example_shapes)


def _sentence_shape(text):
    # Separate operative sentences and clauses from numbered references, tables and citations.
    sentences = len(re.findall(r'(?<!\bart)\.(?:\s|$)|[!?]', text))
    return sentences, text.count(';'), text.count(':')


def procedure_paragraph_shapes(heading, previous, amended):
    """Reject an extra statement inside a recognized old or revised procedural paragraph."""
    if ', das inscricoes,' in heading:
        expected = ([(1, 0, 1)], [(1, 0, 1)])
    elif ', das provas,' in heading:
        expected = ([(2, 0, 0), (2, 1, 0), (1, 0, 0)], [(2, 0, 0), (1, 0, 0), (1, 0, 0)])
    elif ', da apuracao da nota final' in heading:
        expected = ([(1, 0, 0)], [(2, 0, 0)])
    else:
        expected = ([(1, 0, 0)], [(1, 0, 0)])
    return ([_sentence_shape(text) for text in previous], [_sentence_shape(text) for text in amended]) == expected
