"""User source definitions shared by protocol and evidence regression fixtures."""
from backend.collectors.registry import register_targets, validate_source, _research_source


def source_definition(url='https://publisher.org.br/listing', **changes):
    value = {'label': 'User supplied public source', 'url': url, 'adapter': 'html',
             'jurisdiction': 'federal', 'branch': 'judiciary', 'role': 'institution',
             'geography': {'jurisdiction': 'federal', 'state': None, 'municipality_id': None},
             'allowed_hosts': [__import__('urllib.parse', fromlist=['urlsplit']).urlsplit(url).hostname],
             'path_prefix': '/', 'config': {}, 'enabled': True}
    value.update(changes)
    return validate_source(value)


def register_source(url='https://publisher.org.br/listing', **changes):
    definition = source_definition(url, **changes)
    definition['research_context'] = {'states': [], 'search_terms': ['concurso'],
                                      'role_terms': ['Analista de TI', 'Analista de Sistemas', 'Tecnologia da Informação']}
    definition = _research_source(definition)
    register_targets([definition])
    return definition


def organizer_context(parent, organizer, **context):
    """Supply explicit organizer evidence for synthetic collection scenarios."""
    return {**context, 'source_authorities': [{'url': organizer, 'role': 'organizer',
        'discovered_from': parent, 'evidence': 'Banca organizadora do concurso (test fixture)'}]}
