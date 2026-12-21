"""
Facade — RAGEngine (orchestrateur).

Façade / composition root qui orchestre Retriever, Indexer et Generator.
DIP : dépendances injectées (EmbeddingProvider, LLMClient, pool DB).
"""

from __future__ import annotations

import asyncio
import inspect
from typing import Any

from loguru import logger

from ..protocols import EmbeddingProvider, LLMClient
from ..schemas import LayaPayload
from .generator import Generator  # noqa: E402
from .indexer import Indexer  # noqa: E402
from .retriever import Retriever  # noqa: E402

__all__ = ["RAGEngine"]


class RAGEngine:
    """
    Orchestrateur RAG v6.1 — PostgreSQL + pgvector HNSW.

    DIP appliqué :
    - EmbeddingProvider injecté (pas d'instance interne)
    - LLMClient injecté (pas de httpx direct)
    - Pool DB partagé via database.get_db()

    SRP (PR P1) : les responsabilités sont déléguées à Retriever / Indexer /
    Generator. RAGEngine reste la facade utilisée par l'API (endpoints /chat,
    /documents, /indexing…) et par PGVectorStore.
    """

    def __init__(
        self,
        db_url: str,
        embedding_provider: EmbeddingProvider,
        llm_client: LLMClient,
        model_name: str = "Qwen2.5-7B-Instruct-Q6_K",
        reranker=None,  # étape 4 (G3) : LlamaCppReranker optionnel
    ):
        self.db_url = db_url
        self.model_name = model_name

        # Dépendances injectées
        self.embedding_provider = embedding_provider
        self.llm_client = llm_client
        self._reranker = reranker  # étape 4 : None = pas de rerank (legacy)

        # Composants (SRP) — chaque responsabilité est isolée et testable
        self._retriever = Retriever(embedding_provider, reranker=reranker)
        self._indexer = Indexer(embedding_provider)
        self._generator = Generator(llm_client)

        # Routeur Laya (G3/G4) — planification retrieval
        from ..laya.router import get_laya_router  # import local : évite un cycle
        self._router = get_laya_router()

        # Pool partagé (initialisé dans initialize())
        self._pool: Any = None
        self._closed = False

    # ── Initialisation ─────────────────────────────────────────────────────────

    async def initialize(self) -> None:
        """Emprunte le pool partagé de database.py."""
        from ..database import get_db

        self._pool = await get_db()
        self._retriever.attach_pool(self._pool)
        self._indexer.attach_pool(self._pool)

    # ── Délégation Retriever ──────────────────────────────────────────────────

    async def retrieve(
        self,
        query: str,
        top_k: int | None = None,
        threshold: float | None = None,
        lexical_variant: str | None = None,
        use_reranker: bool | None = None,
    ) -> list[dict[str, Any]]:
        # Si paramètres non fournis, utiliser le routeur Laya pour décider
        if any(p is None for p in (top_k, threshold, lexical_variant, use_reranker)):
            plan = self._router.route(query)

            if top_k is None:
                top_k = plan.top_k
            if threshold is None:
                threshold = plan.threshold
            if lexical_variant is None:
                lexical_variant = plan.lexical_variant
            if use_reranker is None:
                use_reranker = plan.use_reranker

        return await self._retriever.retrieve(
            query, top_k, threshold, lexical_variant, use_reranker
        )

    # ── Délégation Indexer ────────────────────────────────────────────────────

    async def index_chunks(
        self,
        chunks: list[dict[str, Any]],
        file_id: str,
        filename: str,
    ):
        return await self._indexer.index_chunks(chunks, file_id, filename)

    async def get_collection_stats(self) -> dict[str, Any]:
        return await self._indexer.get_collection_stats()

    async def reset_collection(self):
        return await self._indexer.reset_collection()

    # ── Délégation Generator ──────────────────────────────────────────────────

    async def generate(
        self,
        query: str,
        context: str | None = None,
        system_prompt: str = "",
    ) -> str:
        return await self._generator.generate(query, context, system_prompt)

    async def generate_claims(
        self,
        query: str,
        context: str | None = None,
    ) -> LayaPayload:
        """Sortie structurée conforme au contrat du Quality Gate (D1)."""
        return await self._generator.generate_claims(query, context)

    # ── Health checks ──────────────────────────────────────────────────────────

    async def check_llama_health(self) -> bool:
        return await self.llm_client.check_health()

    async def check_embeddings_health(self) -> bool:
        return await asyncio.to_thread(self.embedding_provider.check_health)

    async def check_reranker_health(self) -> bool | None:
        """None : reranker non configuré (optionnel)."""
        if self._reranker is None:
            return None
        return await asyncio.to_thread(self._reranker.check_health)

    async def check_db_health(self) -> None:
        await self._retriever.check_db_health()

    async def close(self) -> None:
        """Ferme les clients HTTP confiés au moteur, une seule fois.

        Le moteur est propriétaire du LLM, des embeddings et du reranker injectés.
        Le pool DB est emprunté : seul ``database.close_db()`` le ferme.
        Toutes les fermetures sont tentées ; la première erreur est relancée.
        """
        if getattr(self, "_closed", False):
            return
        self._closed = True
        erreurs: list[Exception] = []
        for nom in ("llm_client", "embedding_provider", "_reranker"):
            client = getattr(self, nom, None)
            close = getattr(client, "close", None)
            if close is None:
                continue
            try:
                resultat = close()
                if inspect.isawaitable(resultat):
                    await resultat
            except Exception as exc:
                logger.error(f"Fermeture de {type(client).__name__} en échec : {exc}")
                erreurs.append(exc)
        if erreurs:
            raise erreurs[0]
