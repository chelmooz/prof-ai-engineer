"""Monkey Testing Phase 2.5.1.5 — entrées aléatoires, seed fixe, volume borné, hors ligne."""

import random
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from api.database_safety import validate_test_database_url
from api.rag_engine import Indexer, Retriever
from api.rag_engine.retriever import MAX_QUERY_CHARS, _sanitize_query

SEED = 2515
ALPHABET = "abcé à ç œ ß 日本 🚀 ()[]{}<>!&|:*'\"\\;,.-_/@?=%# \t\r\n\x00\x07\ud800$"


def _chaines(n, longueur=200):
    alea = random.Random(SEED)
    for _ in range(n):
        yield "".join(alea.choice(ALPHABET) for _ in range(alea.randint(0, longueur)))


def test_assainissement_toujours_encodable_et_borne():
    for brut in [*_chaines(2000), "x" * 1_000_000]:
        propre = _sanitize_query(brut)
        propre.encode("utf-8")
        assert "\x00" not in propre and len(propre) <= MAX_QUERY_CHARS


def test_detection_de_langue_et_seuil():
    retriever = Retriever(MagicMock())
    for brut in _chaines(1000):
        assert retriever.get_threshold_for_query(brut) in (0.60, 0.72)


def test_url_aleatoire_jamais_autorisee_hors_loopback():
    for brut in _chaines(1000, 60):
        for url in (brut, f"postgresql://u:p@{brut}/x_test", f"postgresql://u:p@db.example/{brut}"):
            try:
                cible = validate_test_database_url(url)
            except ValueError:
                continue
            assert cible.host in {"localhost", "127.0.0.1", "::1"}, repr(url)


@pytest.mark.parametrize(
    "vecteurs",
    [None, np.empty((0, 1024)), np.zeros(1024), np.zeros((1, 3)),
     np.full((1, 1024), np.nan), np.full((1, 1024), np.inf), np.zeros((2, 1024))],
)
async def test_embeddings_invalides_n_ecrivent_rien(vecteurs):
    embeddings = MagicMock(encode=MagicMock(return_value=vecteurs))
    indexer = Indexer(embeddings)
    pool = MagicMock()
    indexer.attach_pool(pool)
    with pytest.raises((ValueError, RuntimeError)):
        await indexer.index_chunks([{"text": "a"}], "f", "f")
    pool.acquire.assert_not_called()


@pytest.mark.parametrize("exc", [ConnectionError(), TimeoutError(), RuntimeError("pg")])
async def test_panne_de_base_propagee(exc):
    retriever = Retriever(MagicMock(encode_single=MagicMock(return_value=np.ones(1024))))
    retriever._search = AsyncMock(side_effect=exc)
    with pytest.raises(type(exc)):
        await retriever.retrieve("tcp")
