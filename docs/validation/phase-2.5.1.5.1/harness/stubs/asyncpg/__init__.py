"""SUBSTITUT d'asyncpg : importable seulement ; toute connexion échoue."""


class Connection: pass
class Pool: pass


async def connect(*a, **k):
    raise OSError("substitut asyncpg : aucune connexion")


async def create_pool(*a, **k):
    raise OSError("substitut asyncpg : aucune connexion")
