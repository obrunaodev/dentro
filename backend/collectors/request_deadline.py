"""Select isolated HTTP execution only inside an explicitly bounded collection scope."""
from contextlib import contextmanager
from contextvars import ContextVar

bounded_transport = ContextVar('dentro_bounded_public_transport', default=False)


@contextmanager
def bounded_public_requests():
    """Apply the total request deadline to this collector call without changing other threads."""
    token = bounded_transport.set(True)
    try:
        yield
    finally:
        bounded_transport.reset(token)
