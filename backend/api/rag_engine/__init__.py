"""
RAG Engine — Package modulaire v6.1.

Exporte l'API publique stable : classes et helpers du Retrieval-Augmented Generation.
"""

# Hérarchie partagée par les tests (evaluate_raw).
import json
from typing import Any

from loguru import logger

from .facade import RAGEngine  # noqa: F401
from .generator import Generator  # noqa: F401
from .indexer import Indexer  # noqa: F401
from .legacy_embeddings import LocalEmbeddingProvider  # noqa: F401
from .protocols import StructuredOutputError
from .retriever import Retriever  # noqa: F401


def evaluate_raw(
    raw: str | bytes | Any,
) -> Any:
    if not isinstance(raw, str) or not raw.strip():
        raise StructuredOutputError("sortie structurée vide")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StructuredOutputError(f"sortie non JSON : {exc}") from exc

    if not isinstance(data, dict):
        raise StructuredOutputError("sortie JSON doit être un objet")

    declined = data.get("declined", False)
    if not isinstance(declined, bool):
        raise StructuredOutputError("declined doit être un booléen")

    claims = data.get("claims")
    if not isinstance(claims, list):
        raise StructuredOutputError("claims doit être une liste")

    for i, claim in enumerate(claims):
        if not isinstance(claim, dict):
            raise StructuredOutputError(f"claim {i} doit être un objet")
        if "text" not in claim:
            raise StructuredOutputError(f"claim {i} manque le champ 'text'")
        if "chunk_id" not in claim:
            raise StructuredOutputError(f"claim {i} manque le champ 'chunk_id'")
        known_claim_keys = {"text", "chunk_id", "quote"}
        for key in claim:
            if key not in known_claim_keys:
                raise StructuredOutputError(
                    f"champ inconnu '{key}' dans la claim {i}"
                )

    known_root_keys = {"declined", "claims"}
    for key in data:
        if key not in known_root_keys:
            raise StructuredOutputError(f"champ inconnu '{key}' à la racine")

    return data


__all__ = [
    "Retriever",
    "Indexer",
    "Generator",
    "RAGEngine",
    "LocalEmbeddingProvider",
    "evaluate_raw",
    "logger",
]


class PGVectorStore:
    """Adaptateur rétrocompatible VectorStore sur les composants RAG modulaires."""

    def __init__(self, db_url: str, embedding_provider):
        self.db_url = db_url
        self.embedding_provider = embedding_provider
        self._pool = None
        self._retriever = Retriever(embedding_provider)
        self._indexer = Indexer(embedding_provider)

    async def initialize(self) -> None:
        from ..database import get_db
        self._pool = await get_db()
        self._retriever.attach_pool(self._pool)
        self._indexer.attach_pool(self._pool)

    async def _ensure_initialized(self) -> None:
        if self._pool is None:
            await self.initialize()

    async def retrieve(self, query_vector, top_k: int, threshold: float,
                       lexical_variant: str = "AND") -> list[dict]:
        await self._ensure_initialized()
        return await self._retriever._search(
            query_vector, top_k, threshold, None, lexical_variant
        )

    async def index_chunks(self, chunks, file_id: str, filename: str) -> None:
        await self._ensure_initialized()
        await self._indexer.index_chunks(chunks, file_id, filename)

    async def get_stats(self) -> dict:
        await self._ensure_initialized()
        return await self._indexer.get_collection_stats()

    async def reset(self) -> None:
        await self._ensure_initialized()
        await self._indexer.reset_collection()

    async def check_health(self) -> bool:
        await self._ensure_initialized()
        try:
            await self._retriever.check_db_health()
            return True
        except Exception:
            return False

    async def close(self) -> None:
        """Détache le pool emprunté. Seul ``database.close_db()`` le ferme."""
        self._pool = None
        self._retriever.attach_pool(None)
        self._indexer.attach_pool(None)


__all__.append("PGVectorStore")
