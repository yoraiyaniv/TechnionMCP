"""Run blocking tool functions in worker threads so one slow call cannot freeze the whole async server."""
import functools

import anyio


def in_thread(fn):
    """Wrap a sync function as an async one that runs it in a thread (contextvars are carried over).

    functools.wraps keeps the original signature, which is what FastMCP reads to build the tool's schema.
    """

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))

    return wrapper
