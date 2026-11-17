"""Read one role and its statutory regime from exact reviewed ranges on the qualified DOU page."""

from rebuild.institutions.source import canonical, digest


_DOCUMENT = '22e725a7ef36b45a1bba894caa8bb513f064a984cbd01ec638f025270cec621a'
_HEADER = 'CARGO 2: ANALISTA JUDICIÁRIO - ÁREA: APOIO ESPECIALIZADO - ESPECIALIDADE: ANÁLISE DE DADOS'
_REGIME = (
    '1.4 Os candidatos nomeados estarão subordinados ao Regime Jurídico Único dos Servidores Civis da União, '
    'das Autarquias e das Fundações Públicas Federais (Lei nº 8.112, de 11 de dezembro de 1990, e suas alterações) '
    'e pela Lei Federal nº 11.416, de 15 de dezembro de 2006, e suas alterações.'
)
_REGIME_ASSERTION = '1.4 Os candidatos nomeados estarão subordinados ao Regime Jurídico Único'


def _range(qualification_id, policy, scope, expected, words):
    reader = policy['reader']
    source = scope['proof']['source']
    if (reader['page_digest'] != _DOCUMENT or source['document_digest'] != _DOCUMENT
            or _HEADER not in reader['required_text'] or _REGIME_ASSERTION not in reader['required_text']
            or len(scope['fragments']) != 1):
        return None
    fragment = scope['fragments'][0]
    if (fragment['page'],fragment['part'],fragment['start'],fragment['stop']) != (1,0,*expected):
        return None
    literal = ' '.join(word['text'] for word in fragment['words'])
    if literal != words:
        return None
    return {'version':1,'scope_id':scope['scope_id'],'source':source,'qualification_id':qualification_id,
            'literal_sha256':digest(canonical(literal))}


def derive_role(qualification_id, policy, scope):
    """Read the printed role number, title, field and linked specialty of Cargo 2."""
    evidence = _range(qualification_id,policy,scope,(1472,1485),_HEADER)
    if evidence is None:
        return None
    return {**evidence,'designation':{'code':2,'title':'Analista Judiciário','area':'Apoio Especializado',
                                     'specialty':'Análise de Dados'}}


def derive_regime(qualification_id, policy, scope):
    """Read the statutory appointment regime independently of the role heading."""
    evidence = _range(qualification_id,policy,scope,(1283,1332),_REGIME)
    if evidence is None:
        return None
    return {**evidence,'admission':'concurso_estatutario','jurisdiction':'federal'}
