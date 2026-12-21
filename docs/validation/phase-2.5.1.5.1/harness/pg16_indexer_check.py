"""Indexer + DDL réels du projet sur un PostgreSQL 16 RÉEL et jetable.

Substitutions (à lire avant d'interpréter) :
  - pilote : libpq via ctypes à la place d'asyncpg ;
  - type `vector` : DOMAIN texte à la place de pgvector (ni dimension ni HNSW).
Vérifie donc les transactions, contraintes et requêtes DELETE/INSERT — pas pgvector.
Usage : PG_DSN="host=... dbname=..." PYTHONPATH=<stubs>:<backend> python3 pg16_indexer_check.py
"""
import asyncio
import ctypes as c
import json
import os
from contextlib import asynccontextmanager

import numpy as np

from api import database
from api.protocols import NoIndexableContentError
from api.rag_engine import Indexer

pq = c.CDLL("libpq.so.5")
for nom, res in [("PQconnectdb", c.c_void_p), ("PQexecParams", c.c_void_p), ("PQexec", c.c_void_p),
                 ("PQresultStatus", c.c_int), ("PQresultErrorMessage", c.c_char_p),
                 ("PQntuples", c.c_int), ("PQnfields", c.c_int), ("PQgetvalue", c.c_char_p),
                 ("PQstatus", c.c_int)]:
    getattr(pq, nom).restype = res
pq.PQconnectdb.argtypes = [c.c_char_p]
pq.PQstatus.argtypes = pq.PQresultStatus.argtypes = [c.c_void_p]
pq.PQresultErrorMessage.argtypes = pq.PQntuples.argtypes = pq.PQnfields.argtypes = [c.c_void_p]
pq.PQgetvalue.argtypes = [c.c_void_p, c.c_int, c.c_int]
pq.PQexec.argtypes = [c.c_void_p, c.c_char_p]
pq.PQexecParams.argtypes = [c.c_void_p, c.c_char_p, c.c_int, c.c_void_p, c.POINTER(c.c_char_p),
                            c.c_void_p, c.c_void_p, c.c_int]


class PGError(Exception):
    pass


class Conn:
    def __init__(self, dsn):
        self.c = pq.PQconnectdb(dsn.encode())
        assert pq.PQstatus(self.c) == 0, "connexion impossible"

    def _run(self, sql, args):
        if args:
            vals = [json.dumps(a) if isinstance(a, (dict, list)) else str(a) for a in args]
            arr = (c.c_char_p * len(vals))(*[v.encode() for v in vals])
            r = pq.PQexecParams(self.c, sql.encode(), len(vals), None, arr, None, None, 0)
        else:
            r = pq.PQexec(self.c, sql.encode())
        if pq.PQresultStatus(r) not in (1, 2):
            raise PGError(pq.PQresultErrorMessage(r).decode().strip())
        return [[pq.PQgetvalue(r, i, j).decode() for j in range(pq.PQnfields(r))]
                for i in range(pq.PQntuples(r))]

    async def execute(self, sql, *args):
        self._run(sql, args)

    async def executemany(self, sql, records):
        for rec in records:
            self._run(sql, rec)

    async def fetchval(self, sql, *args):
        return self._run(sql, args)[0][0]

    async def fetch(self, sql, *args):
        return self._run(sql, args)

    @asynccontextmanager
    async def transaction(self):
        self._run("BEGIN", ())
        try:
            yield
        except BaseException:
            self._run("ROLLBACK", ())
            raise
        self._run("COMMIT", ())


class Pool:
    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


class Emb:
    def encode(self, texts):
        return np.ones((len(texts), 1024), dtype=np.float32)


async def main():
    conn = Conn(os.environ["PG_DSN"])
    print("server_version :", await conn.fetchval("SHOW server_version"))
    await conn.execute("DROP TABLE IF EXISTS rag_chunks")
    await conn.execute("DROP DOMAIN IF EXISTS vector")
    await conn.execute("CREATE DOMAIN vector AS text")
    # DDL réel de la table ; la dimension est perdue avec le domaine de substitution.
    conn_ddl = conn.execute

    async def ddl(sql, *a):
        await conn_ddl(sql.replace("vector(1024)", "vector"), *a)

    class DDL:
        execute = staticmethod(ddl)
        fetchval = staticmethod(conn.fetchval)
        fetch = staticmethod(conn.fetch)

    try:
        await database._create_rag_chunks_table(DDL)
    except PGError as exc:
        print("DDL partiel (objets pgvector non créés) :", str(exc).splitlines()[0])

    idx = Indexer(Emb())
    idx.attach_pool(Pool(conn))

    async def contenu():
        return [r[0] for r in await conn.fetch(
            "SELECT content FROM rag_chunks WHERE file_id='doc' ORDER BY chunk_index")]

    def ok(nom, cond):
        print(("PASS " if cond else "FAIL ") + nom)
        assert cond

    ok("indexation initiale",
       await idx.index_chunks([{"text": "ancien 1"}, {"text": "ancien 2"}], "doc", "a") == 2)
    for nom, chunks in [("liste vide", []), ("chunk blanc", [{"text": " \n"}])]:
        try:
            await idx.index_chunks(chunks, "doc", "a")
            ok(nom, False)
        except NoIndexableContentError:
            ok(f"{nom} : rejet, ancien index intact", await contenu() == ["ancien 1", "ancien 2"])
    # Panne réelle APRÈS le DELETE : une contrainte refuse la 2e ligne insérée.
    await conn.execute(
        "ALTER TABLE rag_chunks ADD CONSTRAINT panne CHECK (content <> 'PANNE')")
    try:
        await idx.index_chunks([{"text": "neuf"}, {"text": "PANNE"}], "doc", "a")
        ok("échec transactionnel", False)
    except PGError:
        ok("échec au 2e INSERT : rollback, ancien index intact",
           await contenu() == ["ancien 1", "ancien 2"])
    ok("remplacement réussi",
       await idx.index_chunks([{"text": "neuf"}], "doc", "a") == 1 and await contenu() == ["neuf"])
    for _ in range(50):
        await idx.index_chunks([{"text": "neuf"}], "doc", "a")
    ok("répétition x50 idempotente", await contenu() == ["neuf"])
    ok("stats", (await idx.get_collection_stats())["total_chunks"] == "1")
    await conn.execute("DELETE FROM rag_chunks WHERE file_id = $1 RETURNING id", "doc")
    ok("suppression explicite", await contenu() == [])


asyncio.run(main())
