"""Exercise an ASGI route without starting a network service."""
import asyncio
import json


async def request(app, method, path, token, body, query=b''):
    """Collect an actual ASGI response using only the standard library."""
    messages, received, complete = [], False, asyncio.Event()
    async def receive():
        nonlocal received
        if not received:
            received = True
            return {'type': 'http.request', 'body': json.dumps(body).encode(), 'more_body': False}
        await complete.wait()
        return {'type': 'http.disconnect'}
    async def send(message):
        messages.append(message)
        if message['type'] == 'http.response.body' and not message.get('more_body', False):
            complete.set()
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method,
        'scheme': 'http', 'path': path, 'raw_path': path.encode(), 'query_string': query,
        'headers': [(b'content-type', b'application/json'), (b'cookie', ('dentro_session='+token).encode())],
        'client': ('127.0.0.1', 1234), 'server': ('test', 80)}
    await asyncio.wait_for(app(scope, receive, send), 15)
    response = next(m for m in messages if m['type'] == 'http.response.start')
    raw = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
    return response['status'], json.loads(raw), dict(response['headers'])
