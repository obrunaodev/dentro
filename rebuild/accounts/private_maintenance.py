"""Keep bounded retry loops separate from request handlers and shutdown cleanly."""
import asyncio
from contextlib import asynccontextmanager
import logging

from starlette.concurrency import run_in_threadpool
from rebuild.delivery.contract import ContractError

from rebuild.accounts import private_http
from rebuild.accounts.store import Denied


@asynccontextmanager
async def periodic(*operations):
    """Run independent durable work once per tick while the enabled runtime is healthy."""
    stop = asyncio.Event()

    async def run():
        while not stop.is_set():
            for operation in operations:
                if stop.is_set():
                    break
                try:
                    await run_in_threadpool(operation)
                except (ContractError, Denied, *private_http.TRANSIENT) as error:
                    logging.getLogger(__name__).warning('Private maintenance will retry (%s)', type(error).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=1)
            except TimeoutError:
                continue

    task = asyncio.create_task(run())
    try:
        yield
    finally:
        stop.set()
        await task
