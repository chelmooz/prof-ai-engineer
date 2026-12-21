"""
Indexer — Indexation et statistiques.

Responsabilité : indexer les chunks dans la base de données et fournir
des statistiques sur la collection. Dépend du pool partagé (database.get_db()).
"""

from __future__ import annotations

import asyncio
from typing import Any

import numpy as np
from loguru import logger

from ..protocols import EmbeddingProvider, NoIndexableContentError, has_indexable_content

__all__ = ["Indexer", "_validate_embeddings", "_build_index_records"]


# Dimension attendue des vecteurs d'embedding, cohérente avec
# database.py (vector(1024)) et LlamaCppEmbeddings.DIMENSION (1024).
EXPECTED_EMBEDDING_DIM = 1024


def _validate_embeddings(embeddings: np.ndarray, name: str) -> None:
    """Détecte les embeddings invalides (NaN, ±inf) et lève RuntimeError.

    Le diagnostic compte les lignes (chunks) qui contiennent AU MOINS UNE
    valeur non finie (NaN, +inf ou -inf). Une ligne est considérée défectueuse
    dès qu'une de ses composantes n'est pas finie.

    Conforme à l'implémentation historique : vérifie np.isfinite() sur tous
    les vecteurs et lève RuntimeError avec le nombre de chunks défectueux.
    """
    if embeddings is None:
        raise ValueError(f"embeddings None dans {name}")
    if embeddings.size == 0:
        raise ValueError(f"embeddings vides dans {name}")
    if embeddings.ndim != 2:
        raise ValueError(
            f"embeddings doivent être un tableau 2D dans {name}, "
            f"reçu {embeddings.ndim}D"
        )

    non_finite_mask = ~np.isfinite(embeddings)
    invalid_rows = int(np.sum(non_finite_mask.any(axis=1)))
    if invalid_rows > 0:
        logger.error(
            f"⚠️  {invalid_rows} vecteurs non finis détectés dans « {name} » — "
            f"indexation annulée"
        )
        raise RuntimeError(
            f"{invalid_rows} embeddings non finis dans {name} — indexation annulée"
        )

    if embeddings.shape[1] != EXPECTED_EMBEDDING_DIM:
        raise ValueError(
            f"dimension d'embedding inattendue dans {name}: "
            f"{embeddings.shape[1]} (attendu {EXPECTED_EMBEDDING_DIM})"
        )


def _build_index_records(
    chunks: list[dict[str, Any]],
    embeddings: np.ndarray,
    file_id: str,
    filename: str,
) -> list[tuple]:
    """Construit les enregistrements d'indexation pour pgvector.

    Contrat de retour : liste de tuples
    (file_id, filename, chunk_index, content, metadata, embedding_list).

    Métadonnées enrichies avec source, chunking_method et les métadonnées
    du chunk d'origine. Provenance préservée.
    """
    records: list[tuple] = []
    for i, (chunk, emb) in enumerate(zip(chunks, embeddings, strict=True)):
        meta: dict[str, Any] = {
            "source": filename,
            "chunking_method": chunk.get("metadata", {}).get(
                "chunking_method", "unknown"
            ),
            **chunk.get("metadata", {}),
        }
        records.append(
            (
                file_id,
                filename,
                i,
                chunk["text"],
                meta,
                emb.tolist(),
            )
        )
    return records


class Indexer:
    """
    Indexe les chunks et gère la collection pgvector (stats + reset).

    DIP : EmbeddingProvider injecté.
    Le pool est partagé via attach_pool() (initialisé par database.get_db()).
    """

    def __init__(self, embedding_provider: EmbeddingProvider):
        self.embedding_provider = embedding_provider
        self._pool: Any = None

    def attach_pool(self, pool: Any) -> None:
        self._pool = pool

    _validate_embeddings = staticmethod(_validate_embeddings)
    _build_index_records = staticmethod(_build_index_records)

    async def index_chunks(
        self,
        chunks: list[dict[str, Any]],
        file_id: str,
        filename: str,
    ) -> int:
        """Indexe des chunks avec encodage batch + INSERT bulk asyncpg.

        Réindexer un ``file_id`` REMPLACE son contenu, dans une transaction :
        tout ou rien. Un verrou consultatif sérialise les écritures concurrentes
        d'un même fichier.

        Une liste vide, ou un chunk sans contenu, est REFUSÉE avant tout accès à
        la base : ce n'est ni un succès ni une demande de suppression. L'ancien
        index reste intact. Supprimer un document est une opération distincte
        (``DELETE /documents/{file_id}``).

        Returns:
            Nombre de chunks écrits (toujours >= 1).

        Raises:
            NoIndexableContentError: rien d'indexable dans ``chunks``.
        """
        if self._pool is None:
            raise RuntimeError(
                "Indexer._pool non initialisé : appeler attach_pool() avant "
                "index_chunks() (initialisé via RAGEngine.initialize() → get_db())"
            )
        if not chunks or not all(has_indexable_content(c["text"]) for c in chunks):
            raise NoIndexableContentError(f"aucun contenu indexable dans « {filename} »")

        texts = [c["text"] for c in chunks]
        logger.info(f"🔢 Encodage batch : {len(texts)} chunks pour « {filename} »...")

        embeddings = await asyncio.to_thread(
            self.embedding_provider.encode, texts
        )

        self._validate_embeddings(embeddings, filename)

        records = self._build_index_records(chunks, embeddings, file_id, filename)

        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", file_id)
            await conn.execute("DELETE FROM rag_chunks WHERE file_id = $1", file_id)
            await conn.executemany(
                """
                INSERT INTO rag_chunks
                    (file_id, filename, chunk_index, content, metadata, embedding)
                VALUES ($1, $2, $3, $4, $5, $6::vector);
                """,
                records,
            )

        logger.info(f"✅ {len(records)} chunks indexés pour « {filename} »")
        return len(records)

    async def get_collection_stats(self) -> dict[str, Any]:
        """Retourne les statistiques réelles de la collection."""
        if self._pool is None:
            raise RuntimeError(
                "Indexer._pool non initialisé : appeler attach_pool() avant "
                "get_collection_stats()"
            )
        async with self._pool.acquire() as conn:
            total = await conn.fetchval("SELECT COUNT(*) FROM rag_chunks;")
            files = await conn.fetchval(
                "SELECT COUNT(DISTINCT file_id) FROM rag_chunks;"
            )
        return {
            "total_chunks": total,
            "total_documents": files,
            "collection_name": "rag_chunks (pgvector HNSW)",
            "backend": "PostgreSQL + pgvector v6.1",
        }

    async def reset_collection(self) -> None:
        """Vide la table rag_chunks et réinitialise les séquences.

        ⚠️  OPÉRATION DESTRUCTIVE : affecte l'intégralité de la table
        rag_chunks (toute la collection RAG). Aucune autre table n'est
        impactée. Utiliser uniquement sur une base de test isolée.
        """
        if self._pool is None:
            raise RuntimeError(
                "Indexer._pool non initialisé : appeler attach_pool() avant "
                "reset_collection()"
            )
        async with self._pool.acquire() as conn:
            count = await conn.fetchval("SELECT COUNT(*) FROM rag_chunks;")
            logger.warning(
                f"⚠️  RESET COLLECTION : {count} chunks vont être supprimés — irréversible"
            )
            await conn.execute("TRUNCATE TABLE rag_chunks RESTART IDENTITY;")
            logger.warning("✅ Collection réinitialisée (TRUNCATE + RESTART IDENTITY)")

    async def check_db_health(self) -> None:
        if self._pool is None:
            raise RuntimeError(
                "Indexer._pool non initialisé : appeler attach_pool() avant "
                "check_db_health()"
            )
        async with self._pool.acquire() as conn:
            await conn.fetchval("SELECT 1;")
