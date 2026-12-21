"""SUBSTITUT de pytest-asyncio (mode auto, une boucle par session)."""
import asyncio
import functools
import inspect

import pytest

mode = "auto"
_loop = None


def _get_loop():
    global _loop
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
    return _loop


def fixture(func=None, **kwargs):
    def deco(f):
        if inspect.isasyncgenfunction(f):
            @functools.wraps(f)
            def wrapper(*a, **k):
                gen = f(*a, **k)
                yield _get_loop().run_until_complete(gen.__anext__())
                try:
                    _get_loop().run_until_complete(gen.__anext__())
                except StopAsyncIteration:
                    pass
        elif inspect.iscoroutinefunction(f):
            @functools.wraps(f)
            def wrapper(*a, **k):
                return _get_loop().run_until_complete(f(*a, **k))
        else:
            wrapper = f
        return pytest.fixture(**kwargs)(wrapper)
    return deco(func) if func else deco


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem):
    if inspect.iscoroutinefunction(pyfuncitem.obj):
        args = {n: pyfuncitem.funcargs[n] for n in pyfuncitem._fixtureinfo.argnames}
        _get_loop().run_until_complete(pyfuncitem.obj(**args))
        return True
    return None
