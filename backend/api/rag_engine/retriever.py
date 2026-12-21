"""
Retriever — Recherche dense + lexicale (FTS) + fusion RRF.

Responsabilité : récupérer les chunks les plus pertinents via pgvector HNSW
et Full-Text Search, avec option de reranking. Déterministe, testable sans base.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

import asyncpg

from ..protocols import EmbeddingProvider
from ..schemas import LayaContextSegment


def _get_logger():
    """Récupère le logger depuis api.rag_engine.

    Permet aux tests de patcher api.rag_engine.logger et d'intercepter
    les appels à logger.info depuis ce module.
    """
    mod = sys.modules.get('api.rag_engine')
    if mod is not None and hasattr(mod, 'logger'):
        return mod.logger
    from loguru import logger
    return logger


__all__ = ["Retriever"]


# ── Helper FTS ────────────────────────────────────────────────────────────────

# Borne de la requête utilisateur : au-delà, ni l'embedding ni le tsquery n'y gagnent.
MAX_QUERY_CHARS = 4000


def _sanitize_query(query: str) -> str:
    """Retire ce que PostgreSQL refuse (NUL, surrogates isolés) et borne la longueur."""
    texte = query.encode("utf-8", "ignore").decode("utf-8").replace("\x00", " ")
    return texte[:MAX_QUERY_CHARS].strip()


def _tsquery_sql(variant: str) -> str:
    """Expression tsquery sur ``$4``, insensible à la ponctuation saisie.

    ``plainto_tsquery`` n'interprète aucun opérateur. La variante OR reprend ses
    lexèmes et remplace le seul opérateur qu'il émet (``&``) par ``|``.
    """
    requete = "plainto_tsquery('simple', $4)"
    if variant == "OR":
        return f"replace({requete}::text, ' & ', ' | ')::tsquery"
    return requete


def _row_to_chunk(row, index: int) -> dict[str, Any]:
    """Convertit une ligne SQL en chunk de retrieval, avec son rang."""
    result: dict[str, Any] = {
        "text": row["content"],
        "metadata": dict(row["metadata"]),
        "score": float(row["score"]) if row["score"] is not None else 0.0,
        "rank": index + 1,
    }
    if "rrf_score" in row:
        result["rrf_score"] = float(row["rrf_score"])
    if "dense_rank" in row and row["dense_rank"] is not None:
        result["dense_rank"] = int(row["dense_rank"])
    if "lexical_rank" in row and row["lexical_rank"] is not None:
        result["lexical_rank"] = int(row["lexical_rank"])
    return result


# ── Retriever ────────────────────────────────────────────────────────────────


class Retriever:
    """
    Recherche les chunks les plus proches via pgvector HNSW.

    DIP : EmbeddingProvider injecté (pas d'instance interne SentenceTransformer).
    Le pool est partagé via attach_pool() (initialisé par database.get_db()).
    """

    def __init__(
        self,
        embedding_provider: EmbeddingProvider,
        reranker=None,  # LlamaCppReranker optionnel
    ):
        self.embedding_provider = embedding_provider
        self._reranker = reranker
        self._pool: asyncpg.Pool | None = None

    def attach_pool(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    RRF_K = 60  # constante standard de la fusion Reciprocal Rank Fusion

    # Seuils par langue (basé sur G6-PRE : FR 0.60, EN 0.72)
    THRESHOLD_BY_LANG = {
        "fr": 0.60,
        "en": 0.72,
        "default": 0.72,
    }

    # Mots français communs pour détection heuristique
    FR_INDICATORS = frozenset({
        "le", "la", "les", "un", "une", "des", "du", "de", "à", "au", "aux",
        "et", "ou", "mais", "donc", "car", "ni", "or", "dans", "sur", "sous",
        "avec", "sans", "pour", "par", "vers", "chez", "entre", "depuis",
        "est", "sont", "était", "étaient", "a", "ont", "fait", "faites",
        "qui", "que", "quoi", "où", "quand", "comment", "pourquoi", "combien",
        "ce", "cet", "cette", "ces", "mon", "ton", "son", "ma", "ta", "sa",
        "notre", "votre", "leur", "mes", "tes", "ses", "nos", "vos", "leurs",
        "je", "tu", "il", "elle", "nous", "vous", "ils", "elles", "me", "te",
        "se", "lui", "y", "en", "ne", "pas", "plus", "moins", "très",
        "bien", "mal", "bon", "mauvais", "grand", "petit", "nouveau", "vieux",
        "même", "autre", "certain", "chaque", "plusieurs", "aucun",
        "tout", "tous", "toute", "toutes", "personne", "rien",
    })

    @staticmethod
    def detect_language(query: str) -> str:
        """Détection heuristique simple de la langue (FR/EN)."""
        if not query:
            return "default"
        words = query.lower().split()
        if not words:
            return "default"
        fr_count = sum(1 for w in words if w in Retriever.FR_INDICATORS)
        if fr_count / len(words) >= 0.2:
            return "fr"
        return "en"

    def get_threshold_for_query(self, query: str, default_threshold: float | None = None) -> float:
        """Respecte le seuil fourni par le routeur/appelant.

        Les seuils linguistiques restent disponibles comme valeurs par défaut
        explicites via ``THRESHOLD_BY_LANG`` ; ils ne doivent pas écraser un
        seuil fourni par l'appelant (notamment 0.0).
        """
        if default_threshold is not None:
            return float(default_threshold)
        lang = self.detect_language(query)
        return self.THRESHOLD_BY_LANG.get(lang, self.THRESHOLD_BY_LANG["default"])

    @staticmethod
    def _build_retrieve_sql(
        query_vec, top_k: int, threshold: float,
        query_text: str | None = None,
        lexical_variant: str = "AND",
    ) -> tuple[str, list]:
        """Fusion RRF dense + lexicale en UNE requête CTE.

        Le seuil cosinus ne filtre que la branche dense. ``score`` est le cosinus
        d'un chunk retenu par cette branche, NULL (rendu 0.0) pour un chunk
        remonté par la seule branche lexicale ; le tri suit ``rrf_score``.
        Les scores NaN (vecteur nul) sont écartés : PostgreSQL les classe
        au-dessus de tout nombre.
        """
        vec = query_vec.tolist()
        limit = top_k * 2
        rrf_k = Retriever.RRF_K

        if query_text:
            sql = f"""
                WITH dense AS (
                    SELECT id, content, metadata, file_id, filename, score,
                           ROW_NUMBER() OVER (ORDER BY score DESC, id) AS r
                    FROM (
                        SELECT id, content, metadata, file_id, filename,
                               1 - (embedding <=> $1::vector) AS score
                        FROM rag_chunks
                        ORDER BY embedding <=> $1::vector
                        LIMIT $2
                    ) AS voisins
                    WHERE score >= $3 AND score <> 'NaN'::float8
                ),
                lex AS (
                    SELECT id, content, metadata, file_id, filename,
                           ROW_NUMBER() OVER (ORDER BY ts_rank(content_tsv, q) DESC, id) AS r
                    FROM rag_chunks,
                         (SELECT {_tsquery_sql(lexical_variant)} AS q) AS requete
                    WHERE content_tsv @@ q
                    ORDER BY ts_rank(content_tsv, q) DESC, id
                    LIMIT $2
                )
                SELECT COALESCE(d.content, l.content) AS content,
                       COALESCE(d.metadata, l.metadata) AS metadata,
                       COALESCE(d.file_id, l.file_id) AS file_id,
                       COALESCE(d.filename, l.filename) AS filename,
                       COALESCE(1.0 / ({rrf_k} + d.r), 0) + COALESCE(1.0 / ({rrf_k} + l.r), 0) AS rrf_score,
                       d.score AS score,
                       d.r AS dense_rank,
                       l.r AS lexical_rank
                FROM dense d
                FULL OUTER JOIN lex l ON d.id = l.id
                ORDER BY rrf_score DESC, COALESCE(d.id, l.id)
                LIMIT $2;
            """
            return sql, [vec, limit, threshold, query_text]

        # Dense seul (pas de query_text passée)
        sql = """
            WITH ranked AS (
                SELECT content, metadata, file_id, filename,
                       1 - (embedding <=> $1::vector) AS score
                FROM rag_chunks
                ORDER BY embedding <=> $1::vector
                LIMIT $2
            )
            SELECT content, metadata, file_id, filename, score FROM ranked
            WHERE score >= $3 AND score <> 'NaN'::float8 ORDER BY score DESC;
        """
        return sql, [vec, limit, threshold]

    async def _search(
        self, query_vec, top_k: int, threshold: float,
        query_text: str | None = None,
        lexical_variant: str = "AND",
    ) -> list[dict[str, Any]]:
        if self._pool is None:
            raise RuntimeError(
                "Retriever._pool non initialisé : appeler attach_pool() avant "
                "_search() (initialisé via RAGEngine.initialize() → get_db())"
            )
        sql, params = self._build_retrieve_sql(
            query_vec, top_k, threshold, query_text, lexical_variant
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)

        return [_row_to_chunk(row, i) for i, row in enumerate(rows[:top_k])]

    @staticmethod
    def to_laya_segment(chunk: dict[str, Any]) -> LayaContextSegment | None:
        """Traduit un résultat de retrieval en segment de contexte Laya."""
        metadata = chunk.get("metadata") or {}
        chunk_id = metadata.get("chunk_id")
        if not chunk_id:
            _get_logger().warning(
                "Chunk sans chunk_id — non conforme au contrat de provenance, "
                "ignoré par le Quality Gate (ré-ingestion requise)"
            )
            return None
        return LayaContextSegment(
            chunk_id=str(chunk_id),
            text=chunk.get("text", ""),
            source=metadata.get("source", "") or "",
            source_id=metadata.get("source_id"),
            declared_format=metadata.get("declared_format"),
            format_verified=metadata.get("format_verified"),
            detected_format=metadata.get("detected_format"),
        )

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        threshold: float | None = None,
        lexical_variant: str = "AND",
        use_reranker: bool = True,
    ) -> list[dict[str, Any]]:
        """Recherche les chunks les plus proches. Requête vide : résultat vide."""
        query = _sanitize_query(query)
        if not query:
            return []
        adaptive_threshold = self.get_threshold_for_query(query, threshold)

        query_vec = await asyncio.to_thread(
            self.embedding_provider.encode_single, query
        )
        results = await self._search(
            query_vec, top_k, adaptive_threshold, query, lexical_variant
        )

        reranker_state = "off"
        if use_reranker and self._reranker and results:
            reranker_state = "on"
            try:
                documents = [r["text"] for r in results]
                rerank_scores = await asyncio.to_thread(
                    self._reranker.rerank, query, documents
                )
                if rerank_scores and len(rerank_scores) == len(results):
                    for i, r in enumerate(results):
                        r["rerank_score"] = rerank_scores[i]
                    results.sort(key=lambda x: x.get("rerank_score", 0.0), reverse=True)
                    _get_logger().debug("Reranker appliqué — résultats réordonnés")
                else:
                    reranker_state = "error:invalid_scores"
                    _get_logger().warning("Reranker a retourné un nombre incorrect de scores")
            except Exception as e:
                reranker_state = f"error:{type(e).__name__}"
                _get_logger().warning(f"Reranker error: {e} — résultats non rerankés")

        n_dense = sum(
            1 for r in results
            if r["score"] >= adaptive_threshold
            and not ("lexical_rank" in r and "dense_rank" not in r)
        )
        n_lexical = len(results) - n_dense
        _get_logger().info(
            f"📚 {len(results)} chunks retenus (top {top_k}) : "
            f"{n_dense} dense ≥ seuil {adaptive_threshold:.2f}, {n_lexical} lexical-only "
            f"(lang={self.detect_language(query)}, "
            f"lexical={lexical_variant}, reranker={reranker_state})"
        )

        return results

    async def check_db_health(self) -> None:
        if self._pool is None:
            raise RuntimeError(
                "Retriever._pool non initialisé : appeler attach_pool() avant "
                "check_db_health()"
            )
        async with self._pool.acquire() as conn:
            await conn.fetchval("SELECT 1;")
