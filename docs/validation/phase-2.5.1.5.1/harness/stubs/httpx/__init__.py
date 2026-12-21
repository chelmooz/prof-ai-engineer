"""SUBSTITUT de httpx : même hiérarchie d'exceptions que httpx 0.28, aucun réseau."""


class HTTPError(Exception):
    pass


class RequestError(HTTPError):
    def __init__(self, message="", request=None):
        super().__init__(message)
        self.request = request


class TransportError(RequestError): pass
class TimeoutException(TransportError): pass
class ConnectTimeout(TimeoutException): pass
class ReadTimeout(TimeoutException): pass
class WriteTimeout(TimeoutException): pass
class PoolTimeout(TimeoutException): pass
class NetworkError(TransportError): pass
class ConnectError(NetworkError): pass
class ReadError(NetworkError): pass
class ProtocolError(TransportError): pass
class RemoteProtocolError(ProtocolError): pass


class HTTPStatusError(HTTPError):
    def __init__(self, message, *, request, response):
        super().__init__(message)
        self.request, self.response = request, response


class _Client:
    def __init__(self, *a, **k): pass
    def post(self, *a, **k): raise ConnectError("substitut : aucun réseau")
    def get(self, *a, **k): raise ConnectError("substitut : aucun réseau")
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self, *a): pass


class Client(_Client):
    pass


class AsyncClient(_Client):
    async def post(self, *a, **k): raise ConnectError("substitut : aucun réseau")
    async def get(self, *a, **k): raise ConnectError("substitut : aucun réseau")
    async def aclose(self): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *a): pass
