"""Expose one bounded anonymous browser session at a time on the private container network."""
import json
import os
import signal
import subprocess
import sys
from threading import Lock

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI()
_session = Lock()


class RenderRequest(BaseModel):
    url: str = Field(min_length=1, max_length=8192)
    permission: dict | None = None
    capture: dict | None = None


def _bounded_render(url, permission=None, capture=None):
    command = [sys.executable, '-m', 'browser_runtime', url]
    if permission is not None:
        from collectors.namespaces import validate_permission
        validate_permission(permission)
        command.append(json.dumps(permission))
    if capture is not None:
        from collectors.browser_client import capture_fingerprint
        capture_fingerprint(url, permission, capture)
        command.append(json.dumps(capture))
    process = subprocess.Popen(command,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        output, error = process.communicate(timeout=55)
    except subprocess.TimeoutExpired as error:
        # Terminate the session, including Chromium children, so one slow site cannot occupy the worker forever.
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise ValueError('Browser rendering exceeded 55 seconds') from error
    if process.returncode != 0:
        raise ValueError(error.decode(errors='replace')[-300:])
    if len(output) > 6 * 1024 * 1024:
        raise ValueError('Browser result exceeded the response limit')
    result = json.loads(output)
    if capture is not None:
        from collectors.browser_client import validated_capture
        validated_capture(result, url, permission, capture)
    return result


@app.post('/render')
def render(body: RenderRequest):
    """Render a public source without accepting cookies, credentials or browser commands."""
    if not _session.acquire(blocking=False):
        raise HTTPException(503, 'Browser worker is busy; retry the queued document')
    try:
        try:
            result = _bounded_render(body.url, body.permission, body.capture)
        except (OSError, ValueError) as error:
            raise HTTPException(502, str(error)[:300]) from error
        return {key: result[key] for key in ('url', 'html', 'elapsed_seconds', 'hosts', 'permission_fingerprint', 'denied_dependencies', 'capture') if key in result}
    finally:
        _session.release()


@app.get('/health')
def health():
    """Report readiness without opening a browser or accessing a GPU."""
    return {'status': 'ok', 'concurrency': 1, 'device': 'cpu'}
