"""Explicit user research inputs shared by evidence fixtures, never by application code."""
from copy import deepcopy


USER_CONTEXT = {
    'role_terms': ['Analista de Sistemas', 'Tecnologia da Informação', 'Informática',
                   'Técnico de TI', 'Analista de TI', 'Sistemas de Informação', 'Ciências da Computação'],
    'search_terms': ['concurso público'],
    'states': [{'code': 'MG', 'name': 'Minas Gerais', 'cities': [{'id': '3106200', 'name': 'Belo Horizonte'}]},
               {'code': 'DF', 'name': 'Distrito Federal', 'cities': []},
               {'code': 'SP', 'name': 'São Paulo', 'cities': []},
               {'code': 'PR', 'name': 'Paraná', 'cities': []},
               {'code': 'PA', 'name': 'Pará', 'cities': []},
               {'code': 'PE', 'name': 'Pernambuco', 'cities': []}],
}


def configured_observation(observation, jurisdiction='municipal', role='institution'):
    """Attach the configured source scope and user interests to a test publication."""
    return {**observation, 'research_context': deepcopy(USER_CONTEXT),
            'source_definition': {'jurisdiction': jurisdiction, 'role': role,
                                  'geography': {'jurisdiction': jurisdiction}}}


def authorize_fixture_documents(observation):
    """Grant explicit test-only document authority so unrelated notice tests isolate contest identity."""
    observation['source_authorities'] = [{'url': document['url'], 'role': 'document',
        'discovered_from': observation['url'], 'evidence': 'Explicit document link in test authority fixture'}
        for document in observation.get('documents', [])]
    return observation
