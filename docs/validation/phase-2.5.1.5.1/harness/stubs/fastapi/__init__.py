"""SUBSTITUT de FastAPI : les routes restent des fonctions ; aucun routage HTTP."""
from types import SimpleNamespace

from starlette.datastructures import UploadFile  # réel
from starlette.requests import Request  # réel
from starlette.responses import Response  # réel

__stub__ = True


class HTTPException(Exception):
    def __init__(self, status_code, detail=None, headers=None):
        super().__init__(status_code, detail)
        self.status_code, self.detail, self.headers = status_code, detail, headers


def Depends(dependency=None):
    return SimpleNamespace(dependency=dependency)


def File(default=None, **_):
    return default


def Query(default=None, **_):
    return default


class FastAPI:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)
        self.state = SimpleNamespace()
        self.dependency_overrides = {}
        self.exception_handlers = {}

    def add_middleware(self, *a, **k):
        pass

    def exception_handler(self, exc):
        def deco(f):
            self.exception_handlers[exc] = f
            return f
        return deco

    def _route(self, *a, **k):
        return lambda f: f

    get = post = delete = put = patch = _route
