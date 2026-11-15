"""Inventory observation SQL boundaries so new raw reads require explicit review."""
import ast
from collections import Counter
import hashlib
import json


def _syntax(node):
    # ast.dump changed its empty-field output across Python versions. SQL audit
    # identities must stay stable between the Mac tooling and the Linux worker.
    if isinstance(node, ast.AST):
        return [type(node).__name__, {name: _syntax(value) for name, value in ast.iter_fields(node)
                                     if value is not None and value != []}]
    if isinstance(node, list):
        return [_syntax(value) for value in node]
    return repr(node)


def _strings(node):
    return ' '.join(part.value for part in ast.walk(node)
                    if isinstance(part, ast.Constant) and isinstance(part.value, str))


def _sql_text(call, function, globals):
    if not call.args:
        return ''
    expressions = [call.args[0]]
    if isinstance(call.args[0], ast.Name):
        variable = call.args[0].id
        expressions += [node.value for node in ast.walk(function) if isinstance(node, (ast.Assign, ast.AugAssign))
            and any(isinstance(target, ast.Name) and target.id == variable
                    for target in (node.targets if isinstance(node, ast.Assign) else [node.target]))]
    names = {part.id for expression in expressions for part in ast.walk(expression) if isinstance(part, ast.Name)}
    expressions += [globals[name] for name in sorted(names & globals.keys())]
    return ' '.join(_strings(expression) for expression in expressions)


def _function_accesses(function, path, scope, globals):
    text = _strings(function)
    names = {node.id for node in ast.walk(function) if isinstance(node, ast.Name)}
    if 'source_observations' not in text and not names & globals.keys():
        return []
    found = []
    for call in ast.walk(function):
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
            continue
        sql = _sql_text(call, function, globals)
        query = (call.func.attr in ('execute', 'executemany', 'copy', 'executescript')
                 and any(word in sql.upper() for word in ('SELECT', 'UPDATE', 'INSERT', 'COPY')))
        decoder = isinstance(call.func.value, ast.Name) and call.func.value.id == 'json' and call.func.attr in ('load', 'loads')
        if not query and not decoder:
            continue
        signature = json.dumps(_syntax(call), sort_keys=True, separators=(',', ':'))+'\n'+sql
        if decoder:
            signature += '\n'+json.dumps(_syntax(function), sort_keys=True, separators=(',', ':'))
        found.append({'path': path, 'scope': scope, 'sha256': hashlib.sha256(signature.encode()).hexdigest()})
    return found


def _scopes(node, prefix=''):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield child, prefix+child.name
        elif isinstance(child, ast.ClassDef):
            yield from _scopes(child, prefix+child.name+'.')
        else:
            yield from _scopes(child, prefix)


def observation_accesses(source, path):
    """Identify observation SQL and decoding sites, including module-level and dynamic copies."""
    if not isinstance(source, str) or not isinstance(path, str):
        raise ValueError('Guard source and path must be text')
    tree = ast.parse(source)
    globals = {target.id: statement.value for statement in tree.body if isinstance(statement, ast.Assign)
               and 'source_observations' in _strings(statement.value)
               for target in statement.targets if isinstance(target, ast.Name)}
    module = ast.Module(body=[node for node in tree.body if not isinstance(node,
        (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))], type_ignores=[])
    found = _function_accesses(module, path, '<module>', globals)
    for function, scope in _scopes(tree):
        found.extend(_function_accesses(function, path, scope, globals))
    return found


def unaudited_accesses(found, approved):
    """Return additions or duplicated sites absent from the reviewed access manifest."""
    if not isinstance(found, list) or not isinstance(approved, list):
        raise ValueError('Guard inventories must be lists')
    def key(row):
        return row['path'], row['scope'], row['sha256']
    remaining = Counter(key(row) for row in approved)
    result = []
    for row in found:
        identity = key(row)
        if remaining[identity]:
            remaining[identity] -= 1
        else:
            result.append(row)
    return result
