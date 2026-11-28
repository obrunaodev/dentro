"""Qualify a reviewed script-to-public-API attachment recipe without executing JS."""
import json
import re
from urllib.parse import urljoin, urlsplit
from rebuild.institutions.source import decode
from rebuild.core.encoding import digest
from rebuild.core.urls import source_url

IDENTIFIER = r'[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*'
STRING = r'"(?:[^"\\\x00-\x1f]|\\["\\/bfnrt]|\\u[0-9a-fA-F]{4})*"'
OPERAND = '(?:' + STRING + '|' + IDENTIFIER + ')'


def validate_recipe(recipe, documents):
    """Require finite reviewed sources, sections, operands and native identity checks."""
    if not isinstance(recipe, dict) or recipe.get('version') != 1 or not isinstance(documents, dict):
        raise ValueError('Supported JavaScript attachment recipe required')
    for name, medium in [('page', 'html'), ('script', 'script'), ('api', 'json'), ('attachment', 'pdf')]:
        if recipe[name] not in documents or documents[recipe[name]]['medium'] != medium:
            raise ValueError('JavaScript recipe source medium differs')
    for field in ('page_sha256', 'script_sha256'):
        if not isinstance(recipe[field], str) or not re.fullmatch('[a-f0-9]{64}', recipe[field]):
            raise ValueError('Reviewed HTML and script digests required')
    if set(recipe['sections']) != {'config', 'event', 'files'}:
        raise ValueError('Three bounded script sections required')
    fragments = list(recipe['router_fragments'])
    for section in recipe['sections'].values():
        fragments += [section['start'], section['end'], *section['required']]
    if (not 1 <= len(fragments) <= 30 or any(not isinstance(s, str) or not 1 <= len(s) <= 3000 for s in fragments)):
        raise ValueError('Bounded reviewed script fragments required')
    for expression in (recipe['api_expression'], recipe['file_expression']):
        concatenate(expression, {name: '' for name in re.findall(IDENTIFIER, expression) if name != 'concat'})
    if (not isinstance(recipe['config_fields'], dict) or not 1 <= len(recipe['config_fields']) <= 8
            or any(not re.fullmatch(IDENTIFIER, name) or not re.fullmatch(IDENTIFIER, field)
                   for name, field in recipe['config_fields'].items())):
        raise ValueError('Bounded literal script configuration required')
    if (not isinstance(recipe['file_bindings'], dict) or not 1 <= len(recipe['file_bindings']) <= 8
            or not isinstance(recipe['native_identity'], list) or len(recipe['native_identity']) > 8
            or not {'issuer', 'event_scope', 'act', 'opening_number'} <= set(recipe['native_identity'])):
        raise ValueError('Bounded attachment bindings and identity required')


def concatenate(expression, bindings):
    """Evaluate a JSON string base followed by concat of strings and bound names."""
    if (not isinstance(expression, str) or not 1 <= len(expression) <= 1000
            or not isinstance(bindings, dict) or len(bindings) > 40):
        raise ValueError('Bounded string-concat expression required')
    grammar = STRING + r'(?:\.concat\(' + OPERAND + r'(?:,' + OPERAND + r')*\))*'
    if not re.fullmatch(grammar, expression):
        raise ValueError('Unsupported script expression')
    first = re.match(STRING, expression).group()
    operands = [first]
    for call in re.finditer(r'\.concat\((' + OPERAND + r'(?:,' + OPERAND + r')*)\)', expression[len(first):]):
        operands.extend(re.findall(OPERAND, call.group(1)))
    result = []
    for operand in operands:
        if not operand.startswith('"') and operand not in bindings:
            raise ValueError('Unbound script operand')
        value = json.loads(operand) if operand.startswith('"') else bindings[operand]
        if not isinstance(value, str) or len(value) > 2048:
            raise ValueError('String script operand required')
        result.append(value)
    value = ''.join(result)
    if len(value) > 2048:
        raise ValueError('Derived URL limit exceeded')
    return value


def _sections(script, recipe):
    """Select unique reviewed scopes and reject changed or disconnected source code."""
    if not isinstance(script, bytes) or not isinstance(recipe, dict):
        raise ValueError('Retained script and reviewed recipe required')
    # The digest pins reviewed control flow, including branch order and prop linkage.
    # This is a finite supported reader, not an interpreter for changed arbitrary JS.
    if digest(script) != recipe['script_sha256']:
        raise ValueError('JavaScript differs from reviewed control flow')
    text, selected, receipts = script.decode('utf-8'), {}, {}
    for name, spec in recipe['sections'].items():
        if text.count(spec['start']) != 1 or text.count(spec['end']) != 1:
            raise ValueError('Unique script section required')
        start, end = text.index(spec['start']), text.index(spec['end'])
        if not 0 < end - start <= 16000:
            raise ValueError('Script section budget exceeded')
        selected[name] = text[start:end]
        if any(selected[name].count(fragment) != 1 for fragment in spec['required']):
            raise ValueError('Reviewed component data linkage missing')
        receipts[name] = {'start': start, 'end': end, 'sha256': digest(selected[name].encode())}
    if any(text.count(fragment) != 1 for fragment in recipe['router_fragments']):
        raise ValueError('Reviewed event router missing')
    return selected, receipts


def _route(policy, captures, recipe):
    """Derive the exact public API URL from the script config and routed page path."""
    from rebuild.events.proof import References
    selected, receipts = _sections(captures[recipe['script']]['raw'], recipe)
    if digest(captures[recipe['page']]['raw']) != recipe['page_sha256']:
        raise ValueError('Initial HTML differs from reviewed JavaScript shell')
    parser = References()
    parser.feed(captures[recipe['page']]['raw'].decode('utf-8'))
    parser.close()
    page = policy['documents'][recipe['page']]['url']
    script = policy['documents'][recipe['script']]['url']
    if script not in {urljoin(page, item) for item in parser.urls}:
        raise ValueError('Initial page does not link reviewed script')
    if parser.anchors:
        raise ValueError('Initial page is not the reviewed anchor-free JavaScript shell')
    bindings = {}
    for name, field in recipe['config_fields'].items():
        matches = re.findall(r'(?<![\w$])' + re.escape(field) + ':(' + STRING + ')', selected['config'])
        if len(matches) != 1:
            raise ValueError('Unique literal script setting required')
        bindings[name] = json.loads(matches[0])
    path, base = urlsplit(page).path, bindings[recipe['route_base']]
    if not base.startswith('/') or not base.endswith('/') or not path.startswith(base):
        raise ValueError('Event route differs from script basename')
    slug = path[len(base):]
    if not re.fullmatch('[A-Za-z0-9_-]{1,100}', slug):
        raise ValueError('One bounded event route parameter required')
    bindings[recipe['route_binding']] = slug
    if selected['event'].count(recipe['api_expression']) != 1:
        raise ValueError('Reviewed API expression missing')
    endpoint = concatenate(recipe['api_expression'], bindings)
    source_url(endpoint)
    if endpoint != policy['documents'][recipe['api']]['url']:
        raise ValueError('Script API expression differs from acquired endpoint')
    return bindings, slug, selected, receipts, endpoint


def _listed_file(policy, captures, recipe, bindings, slug, selected):
    """Bind one exact API file to the reviewed non-GUID, non-legacy concat branch."""
    document = decode(captures[recipe['api']]['raw'])
    if (not isinstance(document, dict) or not isinstance(document[recipe['event_field']], str)
            or document[recipe['event_field']].casefold() != slug.casefold()
            or any(type(document[field]) is not type(value) or document[field] != value
                   for field, value in recipe['api_equals'].items())):
        raise ValueError('Script API data differs from routed event or supported branch')
    entries = document[recipe['files_field']]
    if not isinstance(entries, list) or len(entries) > 500 or any(not isinstance(entry, dict) for entry in entries):
        raise ValueError('Bounded script attachment listing required')
    candidates = [entry for entry in entries if entry[recipe['filename_field']] == recipe['filename']]
    if len(candidates) != 1:
        raise ValueError('Exact script attachment absent or ambiguous')
    entry = candidates[0]
    if any(type(entry[field]) is not type(value) or entry[field] != value for field, value in recipe['file_equals'].items()):
        raise ValueError('Attachment requires an unsupported script branch')
    values = dict(bindings)
    for name, source in recipe['file_bindings'].items():
        kind, field = source.split(':', 1)
        if kind == 'api':
            values[name] = document[field]
        elif kind == 'file':
            values[name] = entry[field]
        elif kind == 'route' and field == recipe['route_binding']:
            values[name] = slug
        else:
            raise ValueError('Unsupported script data binding')
    if selected['files'].count(recipe['file_expression']) != 1:
        raise ValueError('Reviewed attachment expression missing')
    endpoint = concatenate(recipe['file_expression'], values)
    source_url(endpoint)
    if endpoint != policy['documents'][recipe['attachment']]['url']:
        raise ValueError('Script attachment differs from acquired endpoint')
    return endpoint, len(entries), entry


def qualify(policy, captures, texts):
    """Verify one JS-only official attachment and disclose the non-browser method."""
    from rebuild.events.proof import normalized
    if not isinstance(policy, dict) or not isinstance(captures, dict) or not isinstance(texts, dict):
        raise ValueError('Reviewed policy, captures and native texts required')
    recipe = policy['javascript_attachment']
    validate_recipe(recipe, policy['documents'])
    if captures[recipe['script']]['content_type'] not in ('application/javascript', 'text/javascript'):
        raise ValueError('JavaScript source medium differs')
    bindings, slug, selected, receipts, api = _route(policy, captures, recipe)
    endpoint, count, entry = _listed_file(policy, captures, recipe, bindings, slug, selected)
    attachment = recipe['attachment']
    for name in recipe['native_identity']:
        rule = policy['identity'][name]
        if attachment not in rule['documents'] or normalized(rule['text']) not in normalized(texts[attachment]):
            raise ValueError('Native script attachment identity differs: ' + name)
    return {'method': 'bounded_script_public_api', 'javascript_executed': False, 'browser_rendered': False,
            'initial_html_anchor_count': 0, 'page_sha256': captures[recipe['page']]['sha256'],
            'event_parameter': slug, 'api_url': api,
            'script_sha256': captures[recipe['script']]['sha256'], 'sections': receipts,
            'api_sha256': captures[recipe['api']]['sha256'], 'listed_attachment_count': count,
            'qualified_attachment_count': 1, 'attachment': {'source': attachment, 'url': endpoint,
                'sha256': captures[attachment]['sha256'], 'filename': entry[recipe['filename_field']],
                'native_pages': policy['documents'][attachment]['pages'], 'identity_rules': recipe['native_identity']}}
